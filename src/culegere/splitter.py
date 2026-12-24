"""Split current-format digital exam PDFs into exercise images and metadata.

This is the deterministic splitter from Step 0, refactored to work in memory:
it returns exercise crops and answer data as Pillow images instead of writing
files. Import and file naming are handled by the core.

Run:
    uv run python -m culegere.splitter PDF [--scale 3]
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image

DEFAULT_SAMPLES = [
    "IASI_V1_EN_subiect_test antrenament_.pdf",
    "Model_EN_2021.pdf",
    "Simulare_Pitesti_2021.pdf",
]

SUBJECT_RE = re.compile(r"SUBIECTUL\s*(?:AL\s*)?(III|II|I)\b", re.IGNORECASE)
ROMAN = {"I": 1, "II": 2, "III": 3}
ANSWER_LETTER_RE = re.compile(r"(\d+)\s*\.\s*([a-dA-D])\b\s*\)?", re.IGNORECASE)
NUM_LINE_RE = re.compile(r"(?:^|\r?\n)\s*(\d+)\.\s")


@dataclass
class Line:
    y: int
    x0: int
    x1: int


@dataclass
class Row:
    y0: int
    y1: int
    x0: int
    x1: int


@dataclass
class SplitImage:
    part: int
    page: int
    bbox_x: int
    bbox_y: int
    bbox_width: int
    bbox_height: int
    image: Image.Image


@dataclass
class SplitAnswer:
    kind: str
    letter: str | None = None
    image: Image.Image | None = None
    pages: list[int] = field(default_factory=list)


@dataclass
class SplitExercise:
    subject: int
    number: int
    images: list[SplitImage] = field(default_factory=list)
    answer: SplitAnswer | None = None


@dataclass
class SplitResult:
    filename: str
    page_count: int
    exam_pages: int
    answer_key_pages: list[int]
    scale: float
    exercises: list[SplitExercise]


@dataclass
class _Exercise:
    subject: int
    number: int
    images: list[dict] = field(default_factory=list)
    answer: dict | None = None


def render_page(page, scale: float) -> Image.Image:
    """Render a pdfium page as an RGB image on white."""
    img = page.render(scale=scale).to_pil().convert("RGBA")
    bg = Image.new("RGB", img.size, (255, 255, 255))
    bg.paste(img, mask=img.split()[3])
    return bg


def longest_runs(dark: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each row, return (length, start, end) of its longest dark run."""
    h, w = dark.shape
    gap = max(1, round(2 * w / 1786))
    if gap:
        closed = dark.copy()
        for k in range(1, gap + 1):
            closed[:, k:] |= dark[:, :-k]
            closed[:, :-k] |= dark[:, k:]
        dark = closed
    best = np.zeros(h, dtype=np.int32)
    best_end = np.zeros(h, dtype=np.int32)
    cur = np.zeros(h, dtype=np.int32)
    for x in range(w):
        cur = np.where(dark[:, x], cur + 1, 0)
        mask = cur > best
        if mask.any():
            best[mask] = cur[mask]
            best_end[mask] = x
    best_start = best_end - best + 1
    best_start[best == 0] = 0
    return best, best_start, best_end


def group_ys(ys: list[int], tolerance: int = 3) -> list[list[int]]:
    groups: list[list[int]] = []
    for y in ys:
        if groups and y - groups[-1][-1] <= tolerance:
            groups[-1].append(y)
        else:
            groups.append([y])
    return groups


def find_table_lines(img: Image.Image, filter_grids: bool = True) -> tuple[list[Line], int, int]:
    """Find full-width horizontal lines that separate table rows.

    Grid lines are filtered by their regular dense spacing; lines are then
    kept when they start at the table's left border.
    """
    gray = np.asarray(img.convert("L"))
    dark = gray < 128
    _h, w = dark.shape
    best, starts, ends = longest_runs(dark)
    max_run = int(best.max())
    if max_run == 0:
        return [], 0, 0
    ys = [int(y) for y in np.where(best >= 0.4 * max_run)[0]]
    raw: list[tuple[int, int, int]] = []
    for group in group_ys(ys):
        y = int(round(sum(group) / len(group)))
        best_row = max(group, key=lambda yy: int(best[yy]))
        raw.append((y, int(starts[best_row]), int(ends[best_row])))

    tol_x = 0.012 * w
    min_gap = 0.010 * w
    max_gap = 0.045 * w
    grid_flags = [False] * len(raw)
    for i in range(len(raw)):
        if not filter_grids:
            break
        if grid_flags[i]:
            continue
        chain = [i]
        last = i
        while True:
            nxt = None
            for j in range(last + 1, len(raw)):
                yj, x0j, x1j = raw[j]
                yl, x0l, x1l = raw[last]
                gap = yj - yl
                if gap > max_gap:
                    break
                if abs(x0j - x0l) <= tol_x and abs(x1j - x1l) <= tol_x and gap >= min_gap:
                    nxt = j
                    break
            if nxt is None:
                break
            chain.append(nxt)
            last = nxt
        if len(chain) >= 4:
            for k in chain:
                grid_flags[k] = True

    remaining = [raw[i] for i in range(len(raw)) if not grid_flags[i]]
    if not remaining:
        return [], 0, 0

    # Cluster by start x; table row lines share the left border x position.
    start_tol = max(3.0, 0.01 * w)
    clusters: list[list[tuple[int, int, int]]] = []
    for item in sorted(remaining, key=lambda r: (r[1], r[0])):
        if clusters and abs(item[1] - clusters[-1][-1][1]) <= start_tol:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    best_cluster = max(clusters, key=lambda c: (len(c), -min(i[1] for i in c)))
    lengths = sorted(i[2] - i[1] for i in best_cluster)
    med_len = lengths[len(lengths) // 2]
    kept = [i for i in best_cluster if (i[2] - i[1]) >= 0.4 * med_len]
    if not kept:
        return [], 0, 0
    lines = sorted((Line(y=y, x0=x0, x1=x1) for y, x0, x1 in kept), key=lambda ln: ln.y)
    tx0 = int(np.median([ln.x0 for ln in lines]))
    tx1 = int(max(ln.x1 for ln in lines))
    return lines, tx0, tx1


def vertical_lines(dark: np.ndarray, y0: int, y1: int, min_frac: float = 0.75) -> list[int]:
    """X positions of vertical lines spanning most of a row's height."""
    strip = dark[y0:y1]
    if strip.size == 0:
        return []
    frac = strip.mean(axis=0)
    xs = [int(x) for x in np.where(frac > min_frac)[0]]
    return [int(round(sum(g) / len(g))) for g in group_ys(xs, tolerance=2)]


def _border_mask(dark: np.ndarray, x_left: int, x_right: int, unit: float) -> np.ndarray:
    """Rows where both the left and right table borders are dark."""
    tol = max(2, int(round(2 * unit)))
    _h, w = dark.shape
    left = dark[:, max(0, x_left - tol) : min(w, x_left + tol + 1)].any(axis=1)
    right = dark[:, max(0, x_right - tol) : min(w, x_right + tol + 1)].any(axis=1)
    return left & right


def _run_bounds(mask: np.ndarray, y_ref: int, gap_tol: int) -> tuple[int, int] | None:
    """Start and end of the contiguous run of True rows containing y_ref."""
    ys = np.where(mask)[0]
    if len(ys) == 0:
        return None
    pos = int(np.argmin(np.abs(ys - y_ref)))
    if abs(int(ys[pos]) - y_ref) > gap_tol:
        return None
    start_pos = pos
    while start_pos > 0 and int(ys[start_pos]) - int(ys[start_pos - 1]) - 1 <= gap_tol:
        start_pos -= 1
    end_pos = pos
    while end_pos + 1 < len(ys) and int(ys[end_pos + 1]) - int(ys[end_pos]) - 1 <= gap_tol:
        end_pos += 1
    return int(ys[start_pos]), int(ys[end_pos])


def scaled_chars(page, tp, img: Image.Image):
    """Characters converted to the rendered image's pixel coordinates."""
    pw, ph = page.get_size()
    sx = img.width / pw
    sy = img.height / ph
    out = []
    for i in range(tp.count_chars()):
        x1, y1, x2, y2 = tp.get_charbox(i)
        char = tp.get_text_range(i, 1)
        out.append((x1 * sx, (ph - y2) * sy, x2 * sx, (ph - y1) * sy, char))
    return out


def find_headings(page, tp, img: Image.Image, unit: float = 1.0) -> list[tuple[float, int]]:
    """Return (y_top_px, subject_number) for subject headings on a page."""
    chars = scaled_chars(page, tp, img)
    found: list[tuple[float, int]] = []
    used_y: list[float] = []
    for c in chars:
        if c[4].upper() != "S":
            continue
        y = (c[1] + c[3]) / 2
        if any(abs(y - uy) < 12 * unit for uy in used_y):
            continue
        line = sorted(
            [
                d
                for d in chars
                if abs((d[1] + d[3]) / 2 - y) < 14 * unit and d[0] >= c[0] - 3 * unit
            ],
            key=lambda d: d[0],
        )
        text = "".join(d[4] for d in line)
        m = re.match(r"\s*SUBIECTUL\s*(?:AL\s*)?(III|II|I)\b", text, re.IGNORECASE)
        if m:
            found.append((float(c[1]), ROMAN[m.group(1).upper()]))
            used_y.append(y)
    found.sort()
    return found


def find_answer_number(
    chars, row: Row, content_x0: int, unit: float = 1.0
) -> tuple[tuple[int, int, int, int] | None, str | None]:
    """Find the small '1.' style exercise number at the top-left of a row."""
    candidates = [
        c
        for c in chars
        if row.y0 <= (c[1] + c[3]) / 2 <= row.y1
        and content_x0 - 6 * unit <= c[0] <= content_x0 + 100 * unit
        and (c[4].isdigit() or c[4] == ".")
    ]
    if not candidates:
        return None, None
    top_y = min((c[1] + c[3]) / 2 for c in candidates)
    top = [c for c in candidates if abs((c[1] + c[3]) / 2 - top_y) <= 22 * unit]
    top.sort(key=lambda c: c[0])
    first = top[0]
    if not first[4].isdigit():
        return None, None
    cluster = [first]
    for c in top[1:]:
        gap = c[0] - cluster[-1][2]
        if gap <= 10 * unit and (c[4].isdigit() or c[4] == "."):
            cluster.append(c)
        else:
            break
    token = "".join(c[4] for c in cluster)
    if not re.fullmatch(r"\d+\.", token):
        return None, None
    x0 = int(min(c[0] for c in cluster) - 2 * unit)
    y0 = int(min(c[1] for c in cluster) - 2 * unit)
    x1 = int(max(c[2] for c in cluster) + 3 * unit)
    y1 = int(max(c[3] for c in cluster) + 2 * unit)
    return (x0, y0, x1, y1), token


def detect_grid_boxes(
    gray: np.ndarray, min_width_frac: float = 0.25, unit: float = 1.0
) -> list[tuple[int, int, int, int]]:
    """Find rectangular answer-grid boxes: empty regions filled with regular grid lines."""
    h, w = gray.shape
    dark = gray < 128
    best, starts, ends = longest_runs(dark)
    min_len = max(int(100 * unit), int(w * min_width_frac))

    # collect horizontal line segments
    segs: list[tuple[int, int, int]] = []
    for y in range(h):
        if best[y] >= min_len:
            segs.append((y, int(starts[y]), int(ends[y])))

    # group consecutive y's into single lines
    line_groups: list[list[tuple[int, int, int]]] = []
    for seg in segs:
        if line_groups and seg[0] - line_groups[-1][-1][0] <= 2 * unit:
            line_groups[-1].append(seg)
        else:
            line_groups.append([seg])
    hlines = []
    for group in line_groups:
        y = int(round(sum(s[0] for s in group) / len(group)))
        x0 = int(np.median([s[1] for s in group]))
        x1 = int(np.median([s[2] for s in group]))
        hlines.append((y, x0, x1))

    # group lines with matching x spans and regular spacing
    boxes: list[tuple[int, int, int, int]] = []
    used = [False] * len(hlines)
    for i, (y, x0, x1) in enumerate(hlines):
        if used[i]:
            continue
        chain = [(y, x0, x1)]
        used[i] = True
        last_y = y
        while True:
            nxt = None
            for j in range(len(hlines)):
                if used[j]:
                    continue
                yj, x0j, x1j = hlines[j]
                if yj <= last_y:
                    continue
                if abs(x0j - x0) <= 12 * unit and abs(x1j - x1) <= 12 * unit:
                    spacing = yj - last_y
                    if 12 * unit <= spacing <= 90 * unit:
                        nxt = j
                        break
            if nxt is None:
                break
            used[nxt] = True
            chain.append(hlines[nxt])
            last_y = hlines[nxt][0]
        if len(chain) < 4:
            continue
        # regularity check
        ys = [c[0] for c in chain]
        diffs = np.diff(ys)
        if diffs.std() > max(3.0 * unit, diffs.mean() * 0.15):
            continue
        bx0 = min(c[1] for c in chain)
        bx1 = max(c[2] for c in chain)
        by0 = min(c[0] for c in chain)
        by1 = max(c[0] for c in chain)
        region = dark[by0 : by1 + 1, bx0 : bx1 + 1]
        if region.size == 0:
            continue
        row_frac = region.mean(axis=1)
        col_frac = region.mean(axis=0)
        line_rows = row_frac > 0.5
        line_cols = col_frac > 0.5
        for _ in range(max(1, round(2 * unit))):
            line_rows = line_rows | np.roll(line_rows, 1) | np.roll(line_rows, -1)
            line_cols = line_cols | np.roll(line_cols, 1) | np.roll(line_cols, -1)
        mask = region.copy()
        mask[line_rows, :] = False
        mask[:, line_cols] = False
        remaining = int(mask.sum())
        area = region.size
        if remaining > max(int(60 * unit * unit), int(area * 0.0005)):
            # has real content (a figure or table), keep it
            continue

        # Vertical grid lines sometimes continue below the last horizontal
        # grid line up to the table border. Extend over rows that contain
        # only those vertical grid lines.
        col_positions = np.where(line_cols)[0]

        def row_is_grid_only(
            y: int, bx0=bx0, bx1=bx1, dark=dark, col_positions=col_positions
        ) -> bool:
            xs = np.where(dark[y, bx0 : bx1 + 1])[0]
            if len(xs) == 0:
                return False
            if len(xs) > 0.8 * (bx1 - bx0 + 1):
                return True  # horizontal border/grid line
            for x in xs:
                if not np.any(np.abs(col_positions - x) <= max(1, round(unit))):
                    return False
            return True

        while by1 + 1 < h and row_is_grid_only(by1 + 1):
            by1 += 1
        while by0 - 1 >= 0 and row_is_grid_only(by0 - 1):
            by0 -= 1
        boxes.append((bx0, by0, bx1, by1))
    return boxes


def whiten_boxes(arr: np.ndarray, boxes: list[tuple[int, int, int, int]], pad: int = 3) -> None:
    h, w = arr.shape
    for x0, y0, x1, y1 in boxes:
        arr[max(0, y0 - pad) : min(h, y1 + pad + 1), max(0, x0 - pad) : min(w, x1 + pad + 1)] = 255


def compact_image(
    arr: np.ndarray, gap_threshold: int = 160, separator_gap: int = 14, unit: float = 1.0
) -> Image.Image:
    """Trim whitespace and stack content bands separated by large blank gaps."""
    gray = arr if arr.ndim == 2 else arr[:, :, 0]
    nonwhite = gray < 245
    rows = np.where(nonwhite.any(axis=1))[0]
    if len(rows) == 0:
        return Image.new("RGB", (10, 10), (255, 255, 255))
    # split into bands where consecutive nonwhite rows differ by more than threshold
    bands: list[tuple[int, int]] = []
    start = rows[0]
    prev = rows[0]
    for y in rows[1:]:
        if y - prev > gap_threshold * unit:
            bands.append((int(start), int(prev)))
            start = y
        prev = y
    bands.append((int(start), int(prev)))

    pieces: list[Image.Image] = []
    for y0, y1 in bands:
        band = arr[y0 : y1 + 1]
        cols = np.where((band if band.ndim == 2 else band[:, :, 0]) < 245)[1]
        x0, x1 = int(cols.min()), int(cols.max())
        piece = band[:, x0 : x1 + 1]
        if piece.ndim == 2:
            piece = np.stack([piece] * 3, axis=-1)
        pieces.append(Image.fromarray(piece))

    pad = max(2, int(8 * unit))
    sep = max(2, int(separator_gap * unit))
    width = max(p.width for p in pieces) + pad * 2
    height = sum(p.height for p in pieces) + sep * (len(pieces) - 1) + pad * 2
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    y = pad
    for piece in pieces:
        canvas.paste(piece, (pad, y))
        y += piece.height + sep
    return canvas


def trim_whitespace(img: Image.Image, pad: int = 8) -> Image.Image:
    gray = np.asarray(img.convert("L"))
    ys, xs = np.where(gray < 245)
    if len(ys) == 0:
        return img
    x0, x1 = max(0, int(xs.min()) - pad), min(img.width, int(xs.max()) + pad + 1)
    y0, y1 = max(0, int(ys.min()) - pad), min(img.height, int(ys.max()) + pad + 1)
    return img.crop((x0, y0, x1, y1))


def parse_exam_pages(page_texts: list[str]) -> tuple[list[int], list[int]]:
    """Return (exam_page_indices, answer_key_page_indices), 0-based."""
    barem = [i for i, t in enumerate(page_texts) if "BAREM" in t.upper()]
    if not barem:
        return list(range(len(page_texts))), []
    first = barem[0]
    return list(range(first)), list(range(first, len(page_texts)))


def parse_letter_answers(page_texts: list[str], key_pages: list[int]) -> dict[tuple[int, int], str]:
    """Extract letter answers for subjects I and II from the answer key."""
    answers: dict[tuple[int, int], str] = {}
    text = "\n".join(page_texts[i] for i in key_pages)
    headings = [(m.start(), ROMAN[m.group(1).upper()]) for m in SUBJECT_RE.finditer(text)]
    headings.sort()
    for idx, (start, subject) in enumerate(headings):
        if subject not in (1, 2):
            continue
        end = headings[idx + 1][0] if idx + 1 < len(headings) else len(text)
        segment = text[start:end]
        for m in ANSWER_LETTER_RE.finditer(segment):
            number = int(m.group(1))
            if 1 <= number <= 6:
                answers.setdefault((subject, number), m.group(2).lower())
    return answers


def stitch_vertical(images: list[Image.Image], gap: int = 10, unit: float = 1.0) -> Image.Image:
    if not images:
        return Image.new("RGB", (10, 10), (255, 255, 255))
    gp = max(2, int(gap * unit))
    width = max(im.width for im in images)
    height = sum(im.height for im in images) + gp * (len(images) - 1)
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    y = 0
    for im in images:
        canvas.paste(im, (0, y))
        y += im.height + gp
    return trim_whitespace(canvas, pad=max(2, int(6 * unit)))


def find_text_y(page, tp, img: Image.Image, char_index: int) -> tuple[float, float]:
    """Return (x_px, y_top_px) of a character index."""
    x1, y1, x2, y2 = tp.get_charbox(char_index)
    pw, ph = page.get_size()
    sx, sy = img.width / pw, img.height / ph
    return x1 * sx, (ph - y2) * sy


def find_exercise_starts(chars, table_x0: int, unit: float = 1.0) -> list[tuple[int, float]]:
    """Find left-column exercise numbers like '1.' using char positions."""
    digits = [
        c for c in chars if c[4].isdigit() and table_x0 - 4 * unit <= c[0] <= table_x0 + 60 * unit
    ]
    dots = [c for c in chars if c[4] == "."]
    found: list[tuple[int, float]] = []
    for d in digits:
        dcy = (d[1] + d[3]) / 2
        for dot in dots:
            gap = dot[0] - d[2]
            if 0 <= gap <= 22 * unit and abs((dot[1] + dot[3]) / 2 - dcy) <= 15 * unit:
                found.append((int(d[4]), d[1]))
                break
    found.sort(key=lambda t: t[1])
    uniq = []
    seen = set()
    for num, y in found:
        key_y = round(y / max(1.0, 5 * unit))
        if (num, key_y) not in seen:
            seen.add((num, key_y))
            uniq.append((num, y))
    return uniq


def crop_subject3_answers(
    doc, key_pages: list[int], scale: float
) -> tuple[dict[int, Image.Image], dict[int, list[int]]]:
    """Crop the Subject III answer blocks per exercise from answer-key pages."""
    blocks: dict[int, list[Image.Image]] = {}
    pages_for: dict[int, list[int]] = {}
    prev_end_subject = 1
    carry_number: int | None = None
    unit = scale / 3.0

    for page_index in key_pages:
        page = doc[page_index]
        img = render_page(page, scale)
        tp = page.get_textpage()
        headings = find_headings(page, tp, img, unit=unit)
        before = prev_end_subject

        def subject_at(y: float, before=before, headings=headings) -> int:
            subj = before
            for hy, hs in headings:
                if hy <= y:
                    subj = hs
                else:
                    break
            return subj

        lines, tx0, tx1 = find_table_lines(img, filter_grids=False)
        line_ys = [ln.y for ln in lines]
        if not line_ys:
            prev_end_subject = headings[-1][1] if headings else before
            continue
        table_top, table_bottom = line_ys[0], line_ys[-1]
        gray = np.asarray(img.convert("L"))
        dark = gray < 128
        gap_tol = max(2, int(round(3 * unit)))
        mask = _border_mask(dark, tx0, tx1, unit)

        chars = scaled_chars(page, tp, img)
        raw_starts = find_exercise_starts(chars, tx0, unit=unit)
        starts: list[tuple[int, float]] = []
        for num, y_px in raw_starts:
            if 1 <= num <= 6 and subject_at(y_px) == 3:
                starts.append((num, y_px))
        starts.sort(key=lambda t: t[1])
        uniq = []
        seen = set()
        for num, y in starts:
            if num not in seen:
                seen.add(num)
                uniq.append((num, y))
        starts = uniq

        def hline_above(y: float, line_ys=line_ys) -> int | None:
            above = [ly for ly in line_ys if ly <= y + 2]
            return max(above) if above else None

        x_left = max(0, tx0)
        x_right = min(img.width, tx1 + 1)

        # Content above the first exercise number: continuation of the
        # previous page's last Subject III exercise, if it belongs to subject III.
        if carry_number is not None:
            if starts:
                first_y = starts[0][1]
                top_bound = hline_above(first_y - 2)
                area_top = table_top
                run = _run_bounds(mask, table_top, gap_tol)
                if run is not None and run[0] < area_top:
                    # The table row continues from the previous page without
                    # a top border on this page.
                    area_top = run[0]
                if (
                    top_bound is not None
                    and top_bound > area_top + 8 * unit
                    and subject_at(area_top) == 3
                ):
                    crop = img.crop((x_left, area_top, x_right, top_bound + 1))
                    blocks.setdefault(carry_number, []).append(crop)
                    pages_for.setdefault(carry_number, []).append(page_index + 1)
            elif subject_at(table_top) == 3:
                crop = img.crop((x_left, table_top, x_right, table_bottom + 1))
                blocks.setdefault(carry_number, []).append(crop)
                pages_for.setdefault(carry_number, []).append(page_index + 1)

        for i, (num, y_start) in enumerate(starts):
            top = hline_above(y_start - 2)
            if top is None or top < 0 or y_start - top > 120 * unit:
                top = max(0, int(y_start) - 14 * unit)
            if i + 1 < len(starts):
                next_y = starts[i + 1][1]
                bottom = hline_above(next_y - 2)
                if bottom is None or bottom <= y_start:
                    bottom = int(next_y) - 6 * unit
            else:
                bottom = table_bottom
                run = _run_bounds(mask, table_bottom, gap_tol)
                if run is not None and run[1] > bottom:
                    # The last row continues onto the next page; its bottom
                    # border is the end of the vertical table borders.
                    bottom = run[1]
            if bottom <= top:
                continue
            crop = img.crop((x_left, max(0, top), x_right, min(img.height, bottom + 1)))
            blocks.setdefault(num, []).append(crop)
            pages_for.setdefault(num, []).append(page_index + 1)

        if starts:
            carry_number = starts[-1][0]
        prev_end_subject = headings[-1][1] if headings else before

    result = {num: stitch_vertical(parts, unit=unit) for num, parts in blocks.items()}
    return result, pages_for


def subject_for_y(y: float, carried: int, headings: list[tuple[float, int]]) -> int:
    subj = carried
    for hy, hs in headings:
        if hy <= y:
            subj = hs
        else:
            break
    return subj


def split_pdf(pdf_path: Path, scale: float = 3.0) -> SplitResult:
    """Split one current-format exam PDF in memory. Returns exercises and answers."""
    pdf_path = Path(pdf_path)
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page_texts = []
        for i in range(len(doc)):
            tp = doc[i].get_textpage()
            page_texts.append(tp.get_text_range())
            tp.close()
        exam_pages, key_pages = parse_exam_pages(page_texts)
        letters = parse_letter_answers(page_texts, key_pages) if key_pages else {}
        s3_answers: dict[int, Image.Image] = {}
        s3_pages: dict[int, list[int]] = {}
        if key_pages:
            s3_answers, s3_pages = crop_subject3_answers(doc, key_pages, scale)

        exercises: list[_Exercise] = []
        last_ex: _Exercise | None = None
        carried_subject = 1
        unit = scale / 3.0
        pad_top = int(round(3 * unit))
        pad_bot = int(round(2 * unit))

        for page_index in exam_pages:
            page = doc[page_index]
            img = render_page(page, scale)
            tp = page.get_textpage()
            chars = scaled_chars(page, tp, img)
            headings = find_headings(page, tp, img, unit=unit)
            lines, table_x0, table_x1 = find_table_lines(img)
            gray = np.asarray(img.convert("L"))
            dark = gray < 128

            min_row_h = 20 * unit
            row_specs: list[tuple[int, int, set[int], set[int]]] = []

            for i in range(len(lines) - 1):
                li, lj = lines[i], lines[i + 1]
                if lj.y - li.y >= min_row_h:
                    row_specs.append(
                        (
                            li.y,
                            lj.y,
                            {li.x0, lj.x0, table_x0},
                            {li.x1, lj.x1, table_x1},
                        )
                    )
            if lines:
                # A table row can continue across a page break with no border
                # line at the page edge. Use the vertical borders to bound it.
                gap_tol = max(2, int(round(3 * unit)))
                first = lines[0]
                mask = _border_mask(dark, first.x0, first.x1, unit)
                run = _run_bounds(mask, first.y, gap_tol)
                if run is not None and first.y - run[0] >= min_row_h:
                    row_specs.append(
                        (
                            run[0],
                            first.y,
                            {first.x0, table_x0},
                            {first.x1, table_x1},
                        )
                    )
                last = lines[-1]
                mask = _border_mask(dark, last.x0, last.x1, unit)
                run = _run_bounds(mask, last.y, gap_tol)
                if run is not None and run[1] - last.y >= min_row_h:
                    row_specs.append(
                        (
                            last.y,
                            run[1],
                            {last.x0, table_x0},
                            {last.x1, table_x1},
                        )
                    )
            row_specs.sort(key=lambda spec: spec[0])

            rows: list[tuple[int, int, int, int, int]] = []
            for y0, y1, left_targets, right_targets in row_specs:
                vlines = vertical_lines(dark, y0 + pad_top, y1 - pad_bot, min_frac=0.7)
                if len(vlines) < 2:
                    continue
                left, right = vlines[0], vlines[-1]
                if not any(abs(left - t) <= 10 * unit for t in left_targets):
                    continue
                if not any(abs(right - t) <= 10 * unit for t in right_targets):
                    continue
                internal = [x for x in vlines if left + 20 * unit < x < left + 0.3 * (right - left)]
                sep = min(internal) if internal else left
                rows.append((y0, y1, sep, left, right))

            for y0, y1, sep, tx0, tx1 in rows:
                inner_headings = [hy for hy, _ in headings if y0 < hy < y1]
                if inner_headings:
                    y1 = int(min(inner_headings) - 6 * unit)
                    if y1 - y0 < 20 * unit:
                        continue
                content_x0 = int(sep + 3 * unit)
                content_x1 = int(tx1 - 3 * unit)
                row = Row(y0=y0, y1=y1, x0=tx0, x1=tx1)
                if not dark[y0 + pad_top : y1 - pad_bot, content_x0:content_x1].any():
                    continue
                subj = subject_for_y(y0 + 2 * unit, carried_subject, headings)
                num_bbox, num_token = find_answer_number(chars, row, content_x0, unit=unit)
                if num_token:
                    number = int(num_token[:-1])
                    ex = _Exercise(subject=subj, number=number)
                    exercises.append(ex)
                    last_ex = ex
                else:
                    if last_ex is None or last_ex.subject != subj:
                        continue
                    ex = last_ex

                crop = gray[y0 + pad_top : y1 - pad_bot, content_x0:content_x1].copy()
                if num_bbox:
                    nx0, ny0, nx1, ny1 = num_bbox
                    lx0 = max(0, int(nx0 - content_x0))
                    lx1 = min(crop.shape[1], int(nx1 - content_x0))
                    ly0 = max(0, int(ny0 - (y0 + pad_top)))
                    ly1 = min(crop.shape[0], int(ny1 - (y0 + pad_top)))
                    if lx1 > lx0 and ly1 > ly0:
                        crop[ly0:ly1, lx0:lx1] = 255
                grids = detect_grid_boxes(crop, unit=unit)
                whiten_boxes(crop, grids, pad=max(1, int(round(3 * unit))))
                pil_crop = compact_image(crop, unit=unit)
                ex.images.append(
                    {
                        "page": page_index + 1,
                        "bbox": [
                            content_x0,
                            y0 + pad_top,
                            content_x1 - content_x0,
                            y1 - pad_bot - (y0 + pad_top),
                        ],
                        "_pil": pil_crop,
                    }
                )

            if headings:
                carried_subject = headings[-1][1]

        # answers
        for ex in exercises:
            if ex.subject in (1, 2):
                letter = letters.get((ex.subject, ex.number))
                if letter:
                    ex.answer = {"type": "letter", "value": letter}
            elif ex.subject == 3 and ex.number in s3_answers:
                ex.answer = {
                    "type": "image",
                    "image": s3_answers[ex.number],
                    "pages": sorted(set(s3_pages.get(ex.number, []))),
                }

        result_exercises: list[SplitExercise] = []
        for ex in exercises:
            images = [
                SplitImage(
                    part=idx + 1,
                    page=info["page"],
                    bbox_x=info["bbox"][0],
                    bbox_y=info["bbox"][1],
                    bbox_width=info["bbox"][2],
                    bbox_height=info["bbox"][3],
                    image=info["_pil"],
                )
                for idx, info in enumerate(ex.images)
            ]
            answer = None
            if ex.answer is not None:
                if ex.answer["type"] == "letter":
                    answer = SplitAnswer(kind="letter", letter=ex.answer["value"])
                else:
                    answer = SplitAnswer(
                        kind="image",
                        image=ex.answer["image"],
                        pages=ex.answer.get("pages", []),
                    )
            result_exercises.append(
                SplitExercise(
                    subject=ex.subject,
                    number=ex.number,
                    images=images,
                    answer=answer,
                )
            )
        return SplitResult(
            filename=pdf_path.name,
            page_count=len(page_texts),
            exam_pages=len(exam_pages),
            answer_key_pages=[i + 1 for i in key_pages],
            scale=scale,
            exercises=result_exercises,
        )
    finally:
        doc.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Split current-format exam PDFs (dry run)")
    parser.add_argument("pdfs", nargs="+", type=Path, help="PDF files to split")
    parser.add_argument("--scale", type=float, default=3.0)
    args = parser.parse_args()
    for pdf in args.pdfs:
        result = split_pdf(pdf, scale=args.scale)
        answered = sum(1 for e in result.exercises if e.answer is not None)
        print(
            f"{result.filename}: {len(result.exercises)} exercises, "
            f"{answered} with answers, pages={result.page_count}"
        )


if __name__ == "__main__":
    main()
