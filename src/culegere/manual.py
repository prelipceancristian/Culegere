"""Deterministic parser for digital maths manuals.

Extracts numbered problems from the included parts of a manual section
("Probleme propuse" and "Autoevaluare") using the PDF text layer. Produces
cropped images and metadata for preview; it never writes to the bank and never
calls AI.

Run:
    uv run python -m culegere.cli import-manual manual.pdf --section 1.1 --dry-run
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

HEADER_BAND_PT = 60.0
FOOTER_BAND_PT = 35.0
LINE_TOLERANCE_PT = 4.0
ITEM_LEFT_MARGIN_PT = 25.0
PADDING_PT = 3.0
DEFAULT_SCALE = 3.0
OVERLAP_EPSILON = 0.01
SIDE_COLUMN_RATIO = 0.6
SIDE_BLOCK_GAP_PT = 15.0
SIDE_LEFT_CLEARANCE_PT = 8.0
SIDE_BLOCK_MIN_HEIGHT_PT = 40.0
SIDE_BLOCK_MIN_WIDTH_PT = 90.0
SIDE_BLOCK_MIN_FRAGMENTS = 2
SIDE_OWNER_TOLERANCE_PT = 6.0

ITEM_RE = re.compile(r"^\s*(\d+)\.\s")
SECTION_MARKER_RE = re.compile(r"^\d+\.\d+$")

# Heading keys are normalized (lowercase, hyphens normalized, spaces collapsed).
# Included parts are those mapped to a display name; all other headings only
# end the current part.
_HEADING_DISPLAY: dict[str, str | None] = {
    "cuvinte-cheie": None,
    "utilitate": None,
    "situație problemă": None,
    "de reținut": None,
    "observații": None,
    "observație": None,
    "exemple": None,
    "investigație": None,
    "probleme rezolvate": None,
    "mate practică": None,
    "recapitulare și evaluare": None,
    "recapitulare": None,
    "proiect": None,
    "testul": None,
    "evaluare sumativă": None,
    "notă.": None,
    "timp de lucru": None,
    "probleme propuse": "Probleme propuse",
    "autoevaluare": "Autoevaluare",
}
_HEADING_KEYS = tuple(sorted(_HEADING_DISPLAY, key=len, reverse=True))
# Headings that also appear as inline sentences (e.g. "Observație. ...") inside
# exercises must match the whole row exactly.
_HEADING_EXACT = {
    "observație",
    "observații",
    "exemple",
    "investigație",
    "utilitate",
    "situație problemă",
    "mate practică",
    "cuvinte-cheie",
}
EXERCISE_PARTS = ("Probleme propuse", "Autoevaluare")


class ManualError(Exception):
    """Base error for manual parsing."""


class InvalidManualPDF(ManualError):
    """The file is missing or not a readable PDF."""


class NoTextLayer(ManualError):
    """The PDF has no text layer (probably a scan)."""


class SectionNotFound(ManualError):
    """The requested section marker was not found in the PDF."""


@dataclass(frozen=True)
class TextRow:
    """One visual row of text, coordinates in points with origin at top-left."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def top(self) -> float:
        return self.y0

    @property
    def bottom(self) -> float:
        return self.y1


@dataclass(frozen=True)
class PageBlock:
    """A side box (for example a table) floating beside problem text."""

    x0: float
    y0: float
    x1: float
    y1: float
    text: str = ""


@dataclass
class PageLayout:
    """Content rows of one PDF page, ready for layout planning."""

    number: int
    width: float
    height: float
    rows: list[TextRow] = field(default_factory=list)
    blocks: list[PageBlock] = field(default_factory=list)


@dataclass(frozen=True)
class BoxSpec:
    """Crop rectangle in points on one page (origin top-left)."""

    page: int
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class PlacedExercise:
    """An exercise with its crop rectangles before rendering."""

    position: int
    section: str
    part: str
    number_label: str
    boxes: list[BoxSpec] = field(default_factory=list)
    text: str = ""

    @property
    def section_label(self) -> str:
        return f"{self.section} {self.part}"


@dataclass
class ManualImage:
    page: int
    bbox_x: int
    bbox_y: int
    bbox_width: int
    bbox_height: int
    image: Any = None


@dataclass
class ManualExercise:
    position: int
    section: str
    part: str
    number_label: str
    images: list[ManualImage] = field(default_factory=list)

    @property
    def section_label(self) -> str:
        return f"{self.section} {self.part}"


@dataclass
class ManualPlan:
    pdf_path: Path
    filename: str
    page_count: int
    section: str
    pages: list[int] = field(default_factory=list)
    exercises: list[ManualExercise] = field(default_factory=list)


def _normalize(text: str) -> str:
    text = text.replace("\u2011", "-").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _heading_key(text: str) -> str | None:
    """Return the matched heading key, or None when the row is not a heading."""
    normalized = _normalize(text).lower()
    for key in _HEADING_KEYS:
        if key in _HEADING_EXACT:
            if normalized == key:
                return key
            continue
        if normalized.startswith(key):
            rest = normalized[len(key) :]
            if not rest or not rest[0].isalpha():
                return key
    return None


def _heading_display(text: str) -> tuple[bool, str | None]:
    key = _heading_key(text)
    if key is None:
        return False, None
    return True, _HEADING_DISPLAY[key]


def _char_boxes(tp: Any, height: float) -> list[tuple[int, float, float, float, float]]:
    chars: list[tuple[int, float, float, float, float]] = []
    for index in range(tp.count_chars()):
        left, bottom, right, top = tp.get_charbox(index)
        chars.append((index, left, height - top, right, height - bottom))
    return chars


def extract_fragments(tp: Any, height: float) -> list[TextRow]:
    """Extract extraction-order text fragments with their boxes in points."""
    chars = _char_boxes(tp, height)
    kept = [c for c in chars if c[2] > HEADER_BAND_PT and c[4] < height - FOOTER_BAND_PT]

    raw_fragments: list[list[tuple[int, float, float, float, float]]] = []
    current: list[tuple[int, float, float, float, float]] = []
    for char in kept:
        if current:
            _, _, previous_top, _, previous_bottom = current[-1]
            center = (char[2] + char[4]) / 2
            previous_center = (previous_top + previous_bottom) / 2
            if char[0] != current[-1][0] + 1 or abs(center - previous_center) > LINE_TOLERANCE_PT:
                raw_fragments.append(current)
                current = []
        current.append(char)
    if current:
        raw_fragments.append(current)

    fragments: list[TextRow] = []
    for fragment in raw_fragments:
        first_index = fragment[0][0]
        last_index = fragment[-1][0]
        text = _normalize(tp.get_text_range(first_index, last_index - first_index + 1))
        if not text:
            continue
        fragments.append(
            TextRow(
                text=text,
                x0=min(c[1] for c in fragment),
                y0=min(c[2] for c in fragment),
                x1=max(c[3] for c in fragment),
                y1=max(c[4] for c in fragment),
            )
        )
    return fragments


def merge_fragments(fragments: list[TextRow]) -> list[TextRow]:
    """Merge fragments on the same baseline into visual rows."""
    ordered = sorted(fragments, key=lambda f: ((f.y0 + f.y1) / 2, f.x0))
    grouped: list[dict[str, Any]] = []
    for fragment in ordered:
        center = (fragment.y0 + fragment.y1) / 2
        if grouped and abs(center - grouped[-1]["cy"]) <= LINE_TOLERANCE_PT:
            grouped[-1]["fragments"].append(fragment)
            grouped[-1]["cy"] = sum((f.y0 + f.y1) / 2 for f in grouped[-1]["fragments"]) / len(
                grouped[-1]["fragments"]
            )
        else:
            grouped.append({"cy": center, "fragments": [fragment]})

    rows: list[TextRow] = []
    for group in grouped:
        fragments_in_row = sorted(group["fragments"], key=lambda f: f.x0)
        pieces: list[str] = []
        for fragment in fragments_in_row:
            piece = fragment.text.strip()
            if not piece:
                continue
            if (
                pieces
                and not pieces[-1].endswith(" ")
                and not piece.startswith((" ", "\t", ",", ".", ";", ":", ")", "}"))
            ):
                pieces.append(" ")
            pieces.append(piece)
        text = _normalize("".join(pieces))
        if not text:
            continue
        rows.append(
            TextRow(
                text=text,
                x0=min(f.x0 for f in fragments_in_row),
                y0=min(f.y0 for f in fragments_in_row),
                x1=max(f.x1 for f in fragments_in_row),
                y1=max(f.y1 for f in fragments_in_row),
            )
        )
    rows.sort(key=lambda r: (r.y0, r.x0))
    return rows


def _center_inside(block: PageBlock, row: TextRow) -> bool:
    center_x = (row.x0 + row.x1) / 2
    center_y = (row.y0 + row.y1) / 2
    return block.x0 <= center_x <= block.x1 and block.y0 <= center_y <= block.y1


def rows_from_textpage(tp: Any, height: float, blocks: tuple[PageBlock, ...] = ()) -> list[TextRow]:
    """Build baseline rows from a pypdfium2 text page.

    Characters are first grouped into extraction-order fragments (so the
    extracted text keeps its spacing), then fragments on the same baseline are
    merged into visual rows for heading and item detection. Fragments inside
    side blocks are left out.
    """
    fragments = extract_fragments(tp, height)
    if blocks:
        fragments = [f for f in fragments if not any(_center_inside(b, f) for b in blocks)]
    return merge_fragments(fragments)


def detect_side_blocks(fragments: list[TextRow], width: float) -> list[PageBlock]:
    """Find right-column text blocks that sit beside the main problem column.

    A side box (for example a table referenced by a problem) is a vertical
    cluster of fragments in the right part of the page, separated from the
    left-column text by whitespace.
    """
    if not fragments:
        return []
    threshold = width * SIDE_COLUMN_RATIO
    right = [fragment for fragment in fragments if fragment.x0 >= threshold]
    left = [fragment for fragment in fragments if fragment.x0 < threshold]
    clusters: list[dict[str, Any]] = []
    for fragment in sorted(right, key=lambda f: (f.y0, f.x0)):
        merged = False
        for cluster in reversed(clusters):
            if (
                fragment.y0 <= cluster["y1"] + SIDE_BLOCK_GAP_PT
                and fragment.x0 <= cluster["x1"] + 20.0
                and fragment.x1 >= cluster["x0"] - 20.0
            ):
                cluster["x0"] = min(cluster["x0"], fragment.x0)
                cluster["y0"] = min(cluster["y0"], fragment.y0)
                cluster["x1"] = max(cluster["x1"], fragment.x1)
                cluster["y1"] = max(cluster["y1"], fragment.y1)
                cluster["count"] += 1
                cluster["texts"].append(fragment.text)
                merged = True
                break
        if not merged:
            clusters.append(
                {
                    "x0": fragment.x0,
                    "y0": fragment.y0,
                    "x1": fragment.x1,
                    "y1": fragment.y1,
                    "count": 1,
                    "texts": [fragment.text],
                }
            )
    blocks: list[PageBlock] = []
    for cluster in clusters:
        if cluster["count"] < SIDE_BLOCK_MIN_FRAGMENTS:
            continue
        if cluster["y1"] - cluster["y0"] < SIDE_BLOCK_MIN_HEIGHT_PT:
            continue
        crosses = any(
            other.x1 > cluster["x0"] - SIDE_LEFT_CLEARANCE_PT
            and other.y0 < cluster["y1"]
            and other.y1 > cluster["y0"]
            for other in left
        )
        if crosses:
            continue
        blocks.append(
            PageBlock(
                cluster["x0"],
                cluster["y0"],
                cluster["x1"],
                cluster["y1"],
                text=_normalize(" ".join(cluster["texts"])),
            )
        )
    return blocks


def _block_with_background(
    page: Any, block: PageBlock, width: float, height: float
) -> PageBlock | None:
    """Expand a side block to its background box path, when one encloses it.

    Only boxed side elements (tables, notes) are handled; free-standing figures
    have no enclosing background path and are left to normal row cropping.
    """
    best: PageBlock | None = None
    best_area: float | None = None
    for obj in page.get_objects():
        if obj.type != 2:
            continue
        left, bottom, right, top = obj.get_bounds()
        x0, x1 = left, right
        y0, y1 = height - top, height - bottom
        if x0 < 0 or y0 < HEADER_BAND_PT or x1 > width - 2 or y1 > height - FOOTER_BAND_PT:
            continue
        box_width = x1 - x0
        box_height = y1 - y0
        if box_width < max(block.x1 - block.x0, SIDE_BLOCK_MIN_WIDTH_PT):
            continue
        if box_height < block.y1 - block.y0:
            continue
        if box_width > 0.65 * width:
            continue
        if x0 > block.x0 + 1 or x1 < block.x1 - 1 or y0 > block.y0 + 1 or y1 < block.y1 - 1:
            continue
        area = box_width * box_height
        if best_area is None or area < best_area:
            best_area = area
            best = PageBlock(x0, y0, x1, y1, text=block.text)
    return best


def _effective_tops(rows: list[TextRow]) -> list[float]:
    """Return the top of the vertical cluster each row belongs to.

    Rows whose vertical intervals overlap (for example a numbered problem line
    and a multi-line fraction beside it) form one cluster. The cluster top lets
    item boundaries sit before overflow formulas that start above the numbered
    line.
    """
    tops: list[float] = []
    cluster_top = 0.0
    cluster_bottom = -1.0
    for row in rows:
        if row.top < cluster_bottom - OVERLAP_EPSILON:
            cluster_bottom = max(cluster_bottom, row.bottom)
        else:
            cluster_top = row.top
            cluster_bottom = row.bottom
        tops.append(cluster_top)
    return tops


def _box_for_rows(layout: PageLayout, rows: list[TextRow]) -> BoxSpec:
    ordered = sorted(layout.rows, key=lambda r: (r.top, r.x0))
    selected = {id(row) for row in rows}
    indices = [index for index, row in enumerate(ordered) if id(row) in selected]
    first, last = min(indices), max(indices)
    top = min(r.y0 for r in rows)
    bottom = max(r.y1 for r in rows)
    # No left padding: sidebar icons sit in the left margin just beside the text.
    x0 = max(0.0, min(r.x0 for r in rows))
    x1 = min(layout.width, max(r.x1 for r in rows) + PADDING_PT)
    y0 = max(0.0, top - PADDING_PT)
    if first > 0:
        previous_bottom = ordered[first - 1].bottom
        y0 = max(y0, (previous_bottom + top) / 2 if previous_bottom < top else top)
    y1 = min(layout.height, bottom + PADDING_PT)
    if last + 1 < len(ordered):
        next_top = ordered[last + 1].top
        y1 = min(y1, (bottom + next_top) / 2 if next_top > bottom else bottom)
    return BoxSpec(page=layout.number, x0=x0, y0=y0, x1=x1, y1=y1)


def plan_layouts(pages: list[PageLayout], section: str) -> list[PlacedExercise]:
    """Split section page layouts into exercises with crop boxes in points."""
    placed: list[PlacedExercise] = []
    active_part: str | None = None
    current: PlacedExercise | None = None

    for layout in pages:
        rows = sorted(layout.rows, key=lambda r: (r.top, r.x0))
        if not rows:
            continue
        content_left = min(r.x0 for r in rows)
        markers: list[tuple[TextRow, str, str | None]] = []
        for row in rows:
            is_heading, part = _heading_display(row.text)
            if is_heading:
                markers.append((row, "heading", part))
                continue
            match = ITEM_RE.match(row.text)
            if match and row.x0 <= content_left + ITEM_LEFT_MARGIN_PT:
                markers.append((row, "item", match.group(1)))
        markers.sort(key=lambda marker: (marker[0].top, marker[0].x0))

        effective = {id(row): top for row, top in zip(rows, _effective_tops(rows), strict=True)}

        first_marker_top = markers[0][0].top if markers else None
        if active_part is not None and current is not None:
            pre_rows = [
                row
                for row in rows
                if first_marker_top is None or row.top < first_marker_top - OVERLAP_EPSILON
            ]
            if pre_rows:
                current.boxes.append(_box_for_rows(layout, pre_rows))
                piece_text = " ".join(part_row.text for part_row in pre_rows)
                current.text = _normalize(f"{current.text} {piece_text}")

        for index, (row, kind, value) in enumerate(markers):
            if kind == "heading":
                current = None
                active_part = value
                continue
            if active_part is None:
                current = None
                continue
            start = effective[id(row)]
            if index + 1 < len(markers):
                boundary: float | None = effective[id(markers[index + 1][0])]
            else:
                boundary = None
            item_rows = [
                candidate
                for candidate in rows
                if candidate.top >= start - OVERLAP_EPSILON
                and (boundary is None or candidate.top < boundary - OVERLAP_EPSILON)
            ]
            current = PlacedExercise(
                position=len(placed) + 1,
                section=section,
                part=active_part,
                number_label=value or "",
                boxes=[_box_for_rows(layout, item_rows)],
                text=_normalize(" ".join(candidate.text for candidate in item_rows)),
            )
            placed.append(current)

        _attach_blocks(layout, placed)

    return placed


def _block_owner(
    block: PageBlock, page_exercises: list[tuple[float, PlacedExercise]]
) -> PlacedExercise | None:
    """Pick the problem a side block belongs to.

    First look for a figure/table reference in the block's caption text
    ("Figura 15") inside a problem's text, then for a problem saying
    "alăturat", and finally fall back to the problem starting nearest above the
    block.
    """
    block_text = _normalize(block.text).lower()
    references = re.findall(r"(?:figur\w*|tabel\w*)\s+\d+", block_text)
    if references:
        for _, exercise in page_exercises:
            exercise_text = exercise.text.lower()
            if any(reference in exercise_text for reference in references):
                return exercise
    adjacent = [
        exercise
        for _, exercise in page_exercises
        if "alăturat" in exercise.text.lower() or "alaturat" in exercise.text.lower()
    ]
    if len(adjacent) == 1:
        return adjacent[0]
    owner_entry: tuple[float, PlacedExercise] | None = None
    for top, exercise in page_exercises:
        if top <= block.y0 + SIDE_OWNER_TOLERANCE_PT:
            if owner_entry is None or top > owner_entry[0]:
                owner_entry = (top, exercise)
    return owner_entry[1] if owner_entry is not None else None


def _attach_blocks(layout: PageLayout, placed: list[PlacedExercise]) -> None:
    """Attach side blocks to the problem they belong to, as extra images."""
    if not layout.blocks:
        return
    page_exercises: list[tuple[float, PlacedExercise]] = []
    for exercise in placed:
        tops = [box.y0 for box in exercise.boxes if box.page == layout.number]
        if tops:
            page_exercises.append((min(tops), exercise))
    for block in layout.blocks:
        owner = _block_owner(block, page_exercises)
        if owner is None:
            continue
        for exercise in placed:
            for index, box in enumerate(exercise.boxes):
                if box.page != layout.number:
                    continue
                if box.y0 < block.y1 and box.y1 > block.y0 and box.x1 > block.x0 - 1.0:
                    exercise.boxes[index] = BoxSpec(
                        page=box.page,
                        x0=box.x0,
                        y0=box.y0,
                        x1=max(box.x0, block.x0 - 1.0),
                        y1=box.y1,
                    )
        owner.boxes.append(
            BoxSpec(
                page=layout.number,
                x0=max(0.0, block.x0 - PADDING_PT),
                y0=max(0.0, block.y0 - PADDING_PT),
                x1=min(layout.width, block.x1 + PADDING_PT),
                y1=min(layout.height, block.y1 + PADDING_PT),
            )
        )


def _section_sort_key(marker: str) -> tuple[int, ...]:
    return tuple(int(part) for part in marker.split("."))


def parse_section(
    pdf_path: Path,
    section: str,
    *,
    scale: float = DEFAULT_SCALE,
) -> ManualPlan:
    """Parse one manual section into planned exercises with cropped images."""
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        raise InvalidManualPDF(f"Fișierul nu există: {pdf_path}")
    try:
        document = pdfium.PdfDocument(str(pdf_path))
    except Exception as exc:
        raise InvalidManualPDF(f"Fișierul nu este un PDF citibil: {pdf_path}") from exc
    try:
        page_count = len(document)
        if page_count == 0:
            raise InvalidManualPDF(f"PDF-ul nu are pagini: {pdf_path}")
        wanted = _normalize(section)
        pages: list[int] = []
        available: list[str] = []
        any_text = False
        for number in range(1, page_count + 1):
            page = document[number - 1]
            tp = page.get_textpage()
            if tp.count_chars() == 0:
                continue
            any_text = True
            text = tp.get_text_range()
            lines = text.splitlines()
            first_line = _normalize(lines[0]) if lines else ""
            if first_line == wanted:
                pages.append(number)
            if SECTION_MARKER_RE.match(first_line):
                available.append(first_line)
        if not any_text:
            raise NoTextLayer(f"PDF-ul nu are text (probabil este scanat): {pdf_path.name}")
        if not pages:
            sections = ", ".join(sorted(set(available), key=_section_sort_key))
            hint = f" Secțiuni disponibile: {sections}." if sections else ""
            raise SectionNotFound(f"Secțiunea {section!r} nu a fost găsită în PDF.{hint}")

        layouts: list[PageLayout] = []
        for number in pages:
            page = document[number - 1]
            width, height = page.get_size()
            tp = page.get_textpage()
            fragments = extract_fragments(tp, height)
            blocks = [
                expanded
                for expanded in (
                    _block_with_background(page, block, width, height)
                    for block in detect_side_blocks(fragments, width)
                )
                if expanded is not None
            ]
            rows = merge_fragments(
                [f for f in fragments if not any(_center_inside(block, f) for block in blocks)]
            )
            layouts.append(
                PageLayout(number=number, width=width, height=height, rows=rows, blocks=blocks)
            )

        placed = plan_layouts(layouts, wanted)
        if not placed:
            raise ManualError(f"Nu am găsit exerciții în secțiunea {wanted}.")

        layout_by_page = {layout.number: layout for layout in layouts}
        rendered: dict[int, Image.Image] = {}
        exercises: list[ManualExercise] = []
        for exercise in placed:
            images: list[ManualImage] = []
            for box in exercise.boxes:
                layout = layout_by_page[box.page]
                page_image = rendered.get(box.page)
                if page_image is None:
                    page = document[box.page - 1]
                    page_image = page.render(scale=scale).to_pil().convert("RGB")
                    rendered[box.page] = page_image
                image_width, image_height = page_image.size
                sx = image_width / layout.width
                sy = image_height / layout.height
                px0 = max(0, int(round(box.x0 * sx)))
                py0 = max(0, int(round(box.y0 * sy)))
                px1 = min(image_width, int(round(box.x1 * sx)))
                py1 = min(image_height, int(round(box.y1 * sy)))
                if px1 <= px0 or py1 <= py0:
                    continue
                crop = page_image.crop((px0, py0, px1, py1))
                images.append(
                    ManualImage(
                        page=box.page,
                        bbox_x=px0,
                        bbox_y=py0,
                        bbox_width=px1 - px0,
                        bbox_height=py1 - py0,
                        image=crop,
                    )
                )
            if images:
                exercises.append(
                    ManualExercise(
                        position=exercise.position,
                        section=exercise.section,
                        part=exercise.part,
                        number_label=exercise.number_label,
                        images=images,
                    )
                )
    finally:
        document.close()

    return ManualPlan(
        pdf_path=pdf_path,
        filename=pdf_path.name,
        page_count=page_count,
        section=wanted,
        pages=pages,
        exercises=exercises,
    )


def lesson_title(pdf_path: Path, section: str) -> str | None:
    """Read the lesson title printed on the opening page of a section."""
    pdf_path = Path(pdf_path)
    wanted = _normalize(section)
    try:
        document = pdfium.PdfDocument(str(pdf_path))
    except Exception:
        return None
    try:
        for number in range(1, len(document) + 1):
            page = document[number - 1]
            tp = page.get_textpage()
            if tp.count_chars() == 0:
                continue
            lines = tp.get_text_range().splitlines()
            first_line = _normalize(lines[0]) if lines else ""
            if first_line != wanted:
                continue
            height = page.get_size()[1]
            rows = rows_from_textpage(tp, height)
            start = None
            for index, row in enumerate(rows):
                if re.match(r"^lec\w*\s+\d+\s*:", row.text, re.IGNORECASE):
                    start = index
                    break
            if start is None:
                return None
            parts = [rows[start].text]
            for row in rows[start + 1 :]:
                if _heading_key(row.text) is not None or len(parts) >= 4:
                    break
                parts.append(row.text)
            return _normalize(" ".join(parts))
        return None
    finally:
        document.close()


def _slug(text: str) -> str:
    ascii_text = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug or "parte"


def _pages_label(pages: list[int]) -> str:
    if len(pages) == 1:
        return f"pagina {pages[0]}"
    return f"paginile {', '.join(str(page) for page in pages)}"


def write_preview(plan: ManualPlan, out_dir: Path) -> list[Path]:
    """Write crop PNGs and an index.html contact sheet; return written paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    items_html: list[str] = []
    for exercise in plan.exercises:
        image_tags: list[str] = []
        for image_index, image in enumerate(exercise.images, start=1):
            if len(exercise.images) == 1:
                suffix = f"-p{image.page}"
            else:
                suffix = f"-p{image.page}-part{image_index}"
            filename = (
                f"{exercise.position:02d}-{_slug(exercise.part)}-"
                f"{exercise.number_label}{suffix}.png"
            )
            path = out_dir / filename
            image.image.save(path)
            written.append(path)
            image_tags.append(
                f'<img src="{html.escape(filename)}" '
                f'alt="Exercițiul {html.escape(exercise.number_label)}">'
            )
        pages = [image.page for image in exercise.images]
        items_html.append(
            '<article class="item">'
            + "".join(image_tags)
            + '<p class="meta">'
            + f"<strong>{html.escape(exercise.section_label)}</strong>"
            + f" · Exercițiul {html.escape(exercise.number_label)}"
            + f" · poziția {exercise.position} · {_pages_label(pages)}"
            + "</p></article>"
        )

    title = f"Previzualizare manual — secțiunea {html.escape(plan.section)}"
    document = f"""<!DOCTYPE html>
<html lang="ro">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 1000px; margin: 0 auto;
       padding: 1rem; color: #222; }}
h1 {{ font-size: 1.4rem; }}
.muted {{ color: #666; }}
.items {{ display: flex; flex-direction: column; gap: 1rem; }}
.item {{ border: 1px solid #ccc; border-radius: 4px; padding: .75rem; }}
.item img {{ max-width: 100%; border: 1px solid #ddd; margin: .25rem 0; }}
.meta {{ margin: .25rem 0 0; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p class="muted">{len(plan.exercises)} exerciții din {_pages_label(plan.pages)}.</p>
<section class="items">
{"".join(items_html)}
</section>
</body>
</html>
"""
    index_path = out_dir / "index.html"
    index_path.write_text(document, encoding="utf-8")
    written.append(index_path)
    return written
