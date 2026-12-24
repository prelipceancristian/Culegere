from pathlib import Path

import pypdfium2 as pdfium
import pytest

from culegere import cli, manual

SAMPLE = Path("samples/manuals/matematica-8-2025.pdf")
needs_sample = pytest.mark.skipif(not SAMPLE.is_file(), reason="manual sample is not present")


def _rows(page_number: int) -> list[tuple[str, float, float, float, float]]:
    """Independently read text-line boxes (top-left origin, points) from the sample."""
    document = pdfium.PdfDocument(str(SAMPLE))
    try:
        page = document[page_number - 1]
        _, height = page.get_size()
        tp = page.get_textpage()
        chars = []
        for index in range(tp.count_chars()):
            left, bottom, right, top = tp.get_charbox(index)
            chars.append((index, left, height - top, right, height - bottom))
        kept = [c for c in chars if c[2] > 60 and c[4] < height - 35]
        fragments: list[list[tuple[int, float, float, float, float]]] = []
        current: list[tuple[int, float, float, float, float]] = []
        for char in kept:
            if current:
                _, _, prev_top, _, prev_bottom = current[-1]
                if (
                    char[0] != current[-1][0] + 1
                    or abs((char[2] + char[4]) / 2 - (prev_top + prev_bottom) / 2) > 4.0
                ):
                    fragments.append(current)
                    current = []
            current.append(char)
        if current:
            fragments.append(current)
        rows = []
        for fragment in fragments:
            i0, i1 = fragment[0][0], fragment[-1][0]
            text = tp.get_text_range(i0, i1 - i0 + 1).strip()
            if not text:
                continue
            rows.append(
                (
                    text,
                    min(c[1] for c in fragment),
                    min(c[2] for c in fragment),
                    max(c[3] for c in fragment),
                    max(c[4] for c in fragment),
                )
            )
        return rows
    finally:
        document.close()


def _row_with(rows, needle: str) -> tuple[str, float, float, float, float]:
    matches = [row for row in rows if needle in row[0]]
    assert matches, f"no text row containing {needle!r}"
    return matches[0]


def _page_factors(page_number: int, scale: float) -> tuple[float, float]:
    document = pdfium.PdfDocument(str(SAMPLE))
    try:
        page = document[page_number - 1]
        width, height = page.get_size()
        image = page.render(scale=scale).to_pil()
        return width / image.width, height / image.height
    finally:
        document.close()


def _crop_points(exercise: manual.ManualExercise, scale: float = 1.0, index: int = 0):
    image_info = exercise.images[index]
    fx, fy = _page_factors(image_info.page, scale)
    return (
        image_info.bbox_x * fx,
        image_info.bbox_y * fy,
        (image_info.bbox_x + image_info.bbox_width) * fx,
        (image_info.bbox_y + image_info.bbox_height) * fy,
    )


def _exercise(plan: manual.ManualPlan, part: str, number: str) -> manual.ManualExercise:
    for exercise in plan.exercises:
        if exercise.part == part and exercise.number_label == number:
            return exercise
    raise AssertionError(f"missing exercise {part} {number}")


@needs_sample
def test_parse_section_1_1_order_and_labels():
    plan = manual.parse_section(SAMPLE, "1.1", scale=0.5)
    assert plan.filename == "matematica-8-2025.pdf"
    assert plan.page_count == 228
    assert plan.section == "1.1"
    assert plan.pages == [12, 13, 14, 15, 16]
    expected = [("Probleme propuse", str(n)) for n in range(1, 11)] + [
        ("Autoevaluare", str(n)) for n in range(1, 4)
    ]
    assert [(e.part, e.number_label) for e in plan.exercises] == expected
    assert [e.position for e in plan.exercises] == list(range(1, 14))
    for exercise in plan.exercises:
        assert exercise.section == "1.1"
        assert exercise.section_label == f"1.1 {exercise.part}"
        assert len(exercise.images) == 1
        image = exercise.images[0]
        assert image.image.size == (image.bbox_width, image.bbox_height)
    assert [e.images[0].page for e in plan.exercises] == [15] + [16] * 12


@needs_sample
def test_crop_boxes_cover_problems_without_next_item_overlap():
    plan = manual.parse_section(SAMPLE, "1.1", scale=1.0)
    rows = _rows(16)

    def contains(crop, needle: str) -> None:
        _, x0, y0, x1, y1 = _row_with(rows, needle)
        assert crop[0] <= x0 + 0.8
        assert crop[1] <= y0 + 0.8
        assert crop[2] >= x1 - 0.8
        assert crop[3] >= y1 - 0.8

    # Probleme propuse 4: includes every sub-item, excludes item 5 and its formula.
    crop4 = _crop_points(_exercise(plan, "Probleme propuse", "4"))
    for needle in ("4.", "Scrieți câte trei", "Verificați dacă numerele 112", "Arătați că A"):
        contains(crop4, needle)
    next5 = _row_with(rows, "5. Se dau")
    assert crop4[3] <= next5[2] + 0.8

    # Probleme propuse 5: includes the formula that starts above its numbered line.
    crop5 = _crop_points(_exercise(plan, "Probleme propuse", "5"))
    for needle in ("5. Se dau", "Stabiliți câte", "Comparați produsul"):
        contains(crop5, needle)
    overflow5 = [
        row
        for row in rows
        if row[2] > crop4[3] and row[2] < next5[2] and row[0].strip() not in ("", "\uf8f1\uf8fc")
    ]
    assert overflow5
    assert crop5[1] <= min(row[2] for row in overflow5) + 0.8
    next6 = _row_with(rows, "6. Determinați")
    assert crop5[3] <= next6[2] + 0.8

    # Autoevaluare 2: includes sub-items, excludes the formula of Autoevaluare 3.
    rows14 = _rows(16)
    crop12 = _crop_points(_exercise(plan, "Autoevaluare", "2"))
    for needle in ("2. Se consideră", "Stabiliți valoarea de adevăr", "următoarele propoziții"):
        _, x0, y0, x1, y1 = _row_with(rows14, needle)
        assert crop12[0] <= x0 + 0.8
        assert crop12[1] <= y0 + 0.8
        assert crop12[2] >= x1 - 0.8
        assert crop12[3] >= y1 - 0.8
    p3 = _row_with(rows14, "A = B")
    assert crop12[3] >= p3[4] - 0.8
    blocking = [row for row in rows14 if 610.0 < row[2] < 640.0]
    assert blocking
    assert crop12[3] <= min(row[2] for row in blocking) + 0.8

    # No crop reaches into the header or footer bands.
    page_height = 841.89
    for exercise in plan.exercises:
        crop = _crop_points(exercise)
        assert crop[1] >= 60.0
        assert crop[3] <= page_height - 35.0


def test_plan_layouts_cross_page_continuation():
    def row(text: str, x: float, y: float) -> manual.TextRow:
        return manual.TextRow(text=text, x0=x, y0=y, x1=x + 200, y1=y + 12)

    page1 = manual.PageLayout(
        number=1,
        width=500.0,
        height=800.0,
        rows=[
            row("Exemple", 40, 40),
            row("1. Worked example", 50, 60),
            row("Probleme propuse", 40, 90),
            row("1. First problem", 50, 120),
            row("a. first part", 60, 140),
            row("continues on the next page", 50, 700),
        ],
    )
    page2 = manual.PageLayout(
        number=2,
        width=500.0,
        height=800.0,
        rows=[
            row("more of problem one", 50, 70),
            row("2. Second problem", 50, 110),
            row("a. sub part", 60, 130),
            row("Autoevaluare", 40, 200),
            row("1. Self check", 50, 230),
        ],
    )
    placed = manual.plan_layouts([page1, page2], "1.2")
    assert [(p.part, p.number_label) for p in placed] == [
        ("Probleme propuse", "1"),
        ("Probleme propuse", "2"),
        ("Autoevaluare", "1"),
    ]
    assert [p.position for p in placed] == [1, 2, 3]
    assert [b.page for b in placed[0].boxes] == [1, 2]
    first_page1, first_page2 = placed[0].boxes
    assert first_page1.y0 <= 120.0 - 2
    assert first_page1.y1 >= 712.0
    assert first_page2.y0 <= 70.0 - 2
    assert first_page2.y1 >= 82.0
    assert first_page2.y1 <= 110.0
    assert placed[1].boxes[0].y0 <= 110.0 - 2
    assert placed[1].boxes[0].y1 >= 142.0
    assert placed[1].boxes[0].y1 <= 200.0
    assert placed[2].boxes[0].y0 <= 230.0 - 2
    assert placed[2].boxes[0].y1 >= 242.0


@needs_sample
def test_side_table_block_attached_to_owner():
    plan = manual.parse_section(SAMPLE, "1.2", scale=1.0)
    seven = _exercise(plan, "Probleme propuse", "7")
    assert len(seven.images) == 2
    rows = _rows(23)
    table_rows = [row for row in rows if row[1] > 415 and 185 <= row[2] <= 300]
    assert len(table_rows) >= 5

    statement = _crop_points(seven, index=0)
    table = _crop_points(seven, index=1)
    _, x0, y0, x1, y1 = _row_with(rows, "tabelul alăturat")
    assert statement[0] <= x0 + 0.8
    assert statement[1] <= y0 + 0.8
    assert statement[2] >= x1 - 0.8
    assert statement[3] >= y1 - 0.8
    assert statement[2] < min(row[1] for row in table_rows)

    for _, rx0, ry0, rx1, ry1 in table_rows:
        assert table[0] <= rx0 + 0.8
        assert table[1] <= ry0 + 0.8
        assert table[2] >= rx1 - 0.8
        assert table[3] >= ry1 - 0.8
    assert table[1] <= 186.0
    assert table[3] >= 299.0

    eight = _exercise(plan, "Probleme propuse", "8")
    assert len(eight.images) == 1
    crop8 = _crop_points(eight)
    _, x0, y0, x1, y1 = _row_with(rows, "8. Copiați")
    assert crop8[0] <= x0 + 0.8
    assert crop8[1] <= y0 + 0.8
    assert crop8[2] >= x1 - 0.8
    assert crop8[2] < min(row[1] for row in table_rows)
    _, _, _, _, last_bottom = _row_with(rows, "completați spațiile")
    assert crop8[3] >= last_bottom - 0.8


@needs_sample
def test_inline_observation_does_not_end_part():
    plan = manual.parse_section(SAMPLE, "3.1", scale=0.5)
    numbers = [e.number_label for e in plan.exercises if e.part == "Probleme propuse"]
    assert numbers == [str(n) for n in range(1, 18)]
    assert sum(1 for e in plan.exercises if e.part == "Autoevaluare") == 4


@needs_sample
def test_boxed_side_table_split_but_diagrams_not_split():
    plan = manual.parse_section(SAMPLE, "2.1", scale=0.5)
    assert len(_exercise(plan, "Probleme propuse", "4").images) == 2
    diagrams = manual.parse_section(SAMPLE, "3.1", scale=0.5)
    assert len(_exercise(diagrams, "Probleme propuse", "1").images) == 1


def test_detect_side_blocks_synthetic():
    def fragment(text: str, x0: float, y0: float, x1: float, y1: float) -> manual.TextRow:
        return manual.TextRow(text=text, x0=x0, y0=y0, x1=x1, y1=y1)

    fragments = [
        fragment("7. text", 50, 100, 390, 112),
        fragment("more text", 50, 120, 390, 132),
        fragment("8. next", 50, 140, 390, 152),
        fragment("A B", 430, 104, 500, 114),
        fragment("1. -3", 430, 122, 500, 132),
        fragment("a. (0,11)", 480, 140, 540, 150),
    ]
    blocks = manual.detect_side_blocks(fragments, 595)
    assert len(blocks) == 1
    block = blocks[0]
    assert block.x0 == 430
    assert block.y0 == 104
    assert block.x1 == 540
    assert block.y1 == 150

    crossing = [*fragments, fragment("full width", 50, 125, 520, 135)]
    assert manual.detect_side_blocks(crossing, 595) == []


def test_parse_section_errors(tmp_path):
    with pytest.raises(manual.InvalidManualPDF):
        manual.parse_section(tmp_path / "missing.pdf", "1.1")
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(manual.InvalidManualPDF):
        manual.parse_section(corrupt, "1.1")

    blank = tmp_path / "blank.pdf"
    document = pdfium.PdfDocument.new()
    document.new_page(595, 842)
    document.save(str(blank))
    document.close()
    with pytest.raises(manual.NoTextLayer):
        manual.parse_section(blank, "1.1")


@needs_sample
def test_parse_section_unknown_section():
    with pytest.raises(manual.SectionNotFound) as excinfo:
        manual.parse_section(SAMPLE, "9.9", scale=0.5)
    message = str(excinfo.value)
    assert "9.9" in message
    assert "1.1" in message


@needs_sample
def test_cli_import_manual_dry_run(tmp_path, capsys):
    out_dir = tmp_path / "preview"
    code = cli.main(
        [
            "import-manual",
            str(SAMPLE),
            "--section",
            "1.1",
            "--dry-run",
            "--out",
            str(out_dir),
            "--scale",
            "1.0",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "Secțiunea 1.1" in captured.out
    assert "13 exerciții" in captured.out
    assert "Probleme propuse: 10" in captured.out
    assert "Autoevaluare: 3" in captured.out
    pngs = sorted(out_dir.glob("*.png"))
    assert len(pngs) == 13
    assert pngs[0].name == "01-probleme-propuse-1-p15.png"
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert index.count("<img ") == 13
    assert "1.1 Probleme propuse" in index
    assert "Exercițiul 4" in index
    assert "Autoevaluare" in index
    assert not list(out_dir.rglob("culegere.sqlite3"))
    assert not (tmp_path / "bank").exists()


@needs_sample
def test_cli_import_manual_unknown_section_reports_error(tmp_path, capsys):
    out_dir = tmp_path / "missing-section"
    code = cli.main(
        [
            "import-manual",
            str(SAMPLE),
            "--section",
            "9.9",
            "--dry-run",
            "--out",
            str(out_dir),
        ]
    )
    assert code == 1
    assert "Eroare:" in capsys.readouterr().out
    assert not out_dir.exists()
