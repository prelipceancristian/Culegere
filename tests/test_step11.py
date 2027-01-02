import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from culegere import core
from culegere.db import SCHEMA_VERSION, Database
from culegere.webapp import create_app

NOW = "2026-12-26T00:00:00+00:00"
TRANSCRIPTION = (
    "Calculează $\\frac{1}{2}+\\frac{1}{4}$.\\\\ a) Scrie rezultatul.\\\\ b) Compară cu $1$."
)


def _make_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source_id = db.create_source(
            filename="examen.pdf",
            sha256="sha-1",
            page_count=2,
            format="current",
            original_path="originals/sha-1.pdf",
            imported_at=NOW,
        )

        def add(
            position: int,
            *,
            subject: int | None = 1,
            exercise_number: int | None = None,
            transcription: str | None = None,
            topics: list[str] | None = None,
            answer_kind: str | None = None,
            answer_letter: str | None = None,
            answer_image_file: str | None = None,
        ) -> int:
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                subject=subject,
                exercise_number=exercise_number,
                transcription_latex=transcription,
                answer_kind=answer_kind,
                answer_letter=answer_letter,
                answer_image_file=answer_image_file,
                created_at=NOW,
                updated_at=NOW,
            )
            db.replace_exercise_images(
                exercise_id,
                [
                    {
                        "part": 1,
                        "filename": f"images/1/ex-{exercise_id}.png",
                        "page": 1,
                        "bbox_x": 0,
                        "bbox_y": 0,
                        "bbox_width": 10,
                        "bbox_height": 10,
                    }
                ],
            )
            if topics:
                db.replace_exercise_topics(exercise_id, topics)
            return exercise_id

        # 1: transcribed with line breaks, maths, topics and a letter answer.
        first_id = add(
            1,
            exercise_number=1,
            transcription=TRANSCRIPTION,
            topics=["A1.4.a.2"],
            answer_kind="letter",
            answer_letter="b",
        )
        # Two crop parts: the list uses only the first; the detail page shows all.
        db.replace_exercise_images(
            first_id,
            [
                {
                    "part": 1,
                    "filename": f"images/1/ex-{first_id}.png",
                    "page": 1,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 10,
                    "bbox_height": 10,
                },
                {
                    "part": 2,
                    "filename": f"images/1/ex-{first_id}-part2.png",
                    "page": 2,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 10,
                    "bbox_height": 10,
                },
            ],
        )
        # 2: no transcription -> crop image fallback.
        add(
            2,
            exercise_number=2,
            topics=["A1.4.a.2"],
            answer_kind="image",
            answer_image_file="images/1/answer.png",
        )
        # 3: blank transcription -> crop image fallback.
        add(3, exercise_number=3, transcription="   ", topics=["A1.4.a.2"])

    image_dir = bank / "images" / "1"
    image_dir.mkdir(parents=True, exist_ok=True)
    for exercise_id in range(1, 4):
        (image_dir / f"ex-{exercise_id}.png").write_bytes(b"image")
    (image_dir / "ex-1-part2.png").write_bytes(b"image part two")
    (image_dir / "answer.png").write_bytes(b"answer")
    core.create_admin("admin", "password", bank)
    return bank


class _AnchorNestingParser(HTMLParser):
    """Record whether an <input> or <a> appears inside another <a>."""

    def __init__(self) -> None:
        super().__init__()
        self.anchor_depth = 0
        self.nested_anchors = 0
        self.inputs_inside_anchors = 0
        self.inputs: list[dict[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a":
            if self.anchor_depth:
                self.nested_anchors += 1
            self.anchor_depth += 1
        elif tag == "input":
            if self.anchor_depth:
                self.inputs_inside_anchors += 1
            self.inputs.append(attributes)

    def handle_endtag(self, tag):
        if tag == "a":
            self.anchor_depth -= 1


def _parse(html: str) -> _AnchorNestingParser:
    parser = _AnchorNestingParser()
    parser.feed(html)
    return parser


def test_source_page_renders_transcription_first_full_width_rows(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sources/1")
    assert response.status_code == 200
    text = response.text

    # One full-width row per exercise, each wrapped in a single row link.
    assert text.count('<div class="exercise">') == 3
    assert text.count('class="exercise-row"') == 3
    assert 'href="/sources/1/exercises/1"' in text
    assert 'href="/sources/1/exercises/2"' in text
    assert 'href="/sources/1/exercises/3"' in text

    # Transcription-first: exercise 1 shows text with line breaks and maths
    # intact, and no crop image.
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in text
    assert "a) Scrie rezultatul.\nb) Compară cu $1$." in text
    assert "images/1/ex-1.png" not in text
    assert "images/1/ex-1-part2.png" not in text
    assert text.count('<div class="transcription">') == 1

    # Image fallback for exercises 2 and 3 (missing/blank transcription).
    assert "images/1/ex-2.png" in text
    assert "images/1/ex-3.png" in text
    assert 'alt="Exercițiul 2"' in text

    # Existing chrome stays inside the row: badges, answer summary.
    assert "Introducerea factorilor sub radical" in text
    assert "Răspuns:" in text
    assert "litera b" in text

    # No nested anchors and no fixed thumbnail caps in the CSS.
    parsed = _parse(text)
    assert parsed.nested_anchors == 0
    assert not re.search(r"\.exercise img\s*\{[^}]*max-width:\s*260px", text)
    assert not re.search(r"\.match img\s*\{[^}]*max-width:\s*200px", text)
    assert "max-height: 160px" not in text
    assert "max-height: 120px" not in text
    assert re.search(r"\.exercise\s*\{[^}]*display:\s*block", text)
    assert re.search(r"\.exercise img,\s*\.match img\s*\{[^}]*max-width:\s*100%", text)


def test_personalised_match_list_transcription_first_with_working_checkbox(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/personalised", params={"topics": "A1.4.a.2"})
    assert response.status_code == 200
    text = response.text

    assert text.count('<li class="match">') == 3
    assert 'name="exercises" value="1"' in text
    assert 'name="exercises" value="2"' in text
    assert 'name="exercises" value="3"' in text

    # Transcription-first for exercise 1, no crop image.
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in text
    assert "a) Scrie rezultatul.\nb) Compară cu $1$." in text
    assert "images/1/ex-1.png" not in text
    assert "images/1/ex-1-part2.png" not in text
    # Image fallback for exercises 2 and 3.
    assert "images/1/ex-2.png" in text
    assert "images/1/ex-3.png" in text

    # Chrome preserved: label, source filename, topic badges, links to detail.
    assert "Exercițiul 1" in text
    assert "examen.pdf" in text
    assert "Introducerea factorilor sub radical" in text
    assert 'href="/sources/1/exercises/1"' in text
    assert 'href="/sources/1/exercises/2"' in text
    assert 'href="/sources/1/exercises/3"' in text

    # Checkboxes are usable and never nested in an anchor; no nested anchors.
    parsed = _parse(text)
    assert parsed.nested_anchors == 0
    assert parsed.inputs_inside_anchors == 0
    exercise_inputs = [item for item in parsed.inputs if item.get("name") == "exercises"]
    assert len(exercise_inputs) == 3
    assert all(item.get("type") == "checkbox" for item in exercise_inputs)

    # Selecting a subset still builds the sheet with those ids unchanged.
    sheet = client.get("/sheets/personalised/sheet", params={"exercises": ["1", "3"]})
    assert sheet.status_code == 200
    assert sheet.text.count('<div class="sheet-exercise">') == 2
    assert "images/1/ex-1.png" not in sheet.text
    assert "images/1/ex-3.png" in sheet.text

    # Full-width feed CSS, no thumbnail caps.
    assert not re.search(r"\.exercise img\s*\{[^}]*max-width:\s*260px", text)
    assert not re.search(r"\.match img\s*\{[^}]*max-width:\s*200px", text)
    assert "max-height: 160px" not in text
    assert "max-height: 120px" not in text
    assert re.search(r"\.match\s*\{[^}]*display:\s*block", text)


def test_detail_page_keeps_all_images_and_transcription(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sources/1/exercises/1")
    assert response.status_code == 200
    text = response.text
    assert "images/1/ex-1.png" in text
    assert "images/1/ex-1-part2.png" in text
    assert "Transcriere" in text
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in text

    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
