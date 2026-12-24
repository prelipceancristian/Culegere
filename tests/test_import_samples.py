import hashlib
import shutil
from pathlib import Path

import pytest
from PIL import Image

from culegere import cli, core
from culegere.core import (
    ADMIN,
    Actor,
    PermissionDenied,
    UnsupportedFormat,
    edit_exercise,
    import_pdf,
    list_exercises,
    list_sources,
    read_exercise,
)
from culegere.splitter import SplitResult

SAMPLES = Path("samples")
REQUIRED = [
    "IASI_V1_EN_subiect_test antrenament_.pdf",
    "Model_EN_2021.pdf",
    "Simulare_Pitesti_2021.pdf",
]
SCALE = 1.5
TEACHER = Actor("teacher")
pytestmark = pytest.mark.skipif(
    not all((SAMPLES / name).exists() for name in REQUIRED),
    reason="sample PDFs are not present",
)

NEW_SAMPLES_LETTER_ANSWERS = {
    "Constanta_aprilie_2024.pdf": {
        (1, 1): "c",
        (1, 2): "a",
        (1, 3): "d",
        (1, 4): "b",
        (1, 5): "c",
        (1, 6): "a",
        (2, 1): "a",
        (2, 2): "c",
        (2, 3): "c",
        (2, 4): "c",
        (2, 5): "d",
        (2, 6): "d",
    },
    "EN_2023_rezerva.pdf": {
        (1, 1): "c",
        (1, 2): "c",
        (1, 3): "a",
        (1, 4): "b",
        (1, 5): "c",
        (1, 6): "a",
        (2, 1): "d",
        (2, 2): "c",
        (2, 3): "d",
        (2, 4): "b",
        (2, 5): "c",
        (2, 6): "d",
    },
    "Simulare_Cluj_febr.2023.pdf": {
        (1, 1): "c",
        (1, 2): "b",
        (1, 3): "d",
        (1, 4): "d",
        (1, 5): "c",
        (1, 6): "a",
        (2, 1): "b",
        (2, 2): "b",
        (2, 3): "c",
        (2, 4): "d",
        (2, 5): "d",
        (2, 6): "a",
    },
}

STEP0_LETTER_ANSWERS = {
    "IASI_V1_EN_subiect_test antrenament_.pdf": {
        (1, 1): "d",
        (1, 2): "b",
        (1, 3): "a",
        (1, 4): "a",
        (1, 5): "c",
        (1, 6): "a",
        (2, 1): "d",
        (2, 2): "d",
        (2, 3): "c",
        (2, 4): "b",
        (2, 5): "c",
        (2, 6): "b",
    },
    "Model_EN_2021.pdf": {
        (1, 1): "d",
        (1, 2): "a",
        (1, 3): "d",
        (1, 4): "c",
        (1, 5): "c",
        (1, 6): "b",
        (2, 1): "b",
        (2, 2): "c",
        (2, 3): "b",
        (2, 4): "c",
        (2, 5): "c",
        (2, 6): "b",
    },
}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exercises_by_key(exercises: list[dict]) -> dict[tuple[int, int], dict]:
    return {(e["subject"], e["exercise_number"]): e for e in exercises}


@pytest.fixture(scope="module")
def imported_bank(tmp_path_factory):
    bank_dir = tmp_path_factory.mktemp("bank")
    hashes_before = {name: file_sha256(SAMPLES / name) for name in REQUIRED}
    summaries = {}
    for name in REQUIRED:
        summaries[name] = import_pdf(ADMIN, bank_dir, SAMPLES / name, scale=SCALE)
    return bank_dir, summaries, hashes_before


@pytest.fixture
def fresh_bank(tmp_path):
    return tmp_path / "bank"


def test_imports_three_sources_with_18_exercises_each(imported_bank):
    bank_dir, summaries, _ = imported_bank
    sources = list_sources(ADMIN, bank_dir)
    assert [s["filename"] for s in sources] == REQUIRED
    assert len(sources) == 3
    for name in REQUIRED:
        source = next(s for s in sources if s["filename"] == name)
        assert source["exercise_count"] == 18
        assert source["format"] == "current"
        assert not Path(source["original_path"]).is_absolute()
        assert summaries[name].source_id == source["id"]
        assert not summaries[name].already_imported
        assert summaries[name].exercises_created == 18

        exercises = list_exercises(ADMIN, bank_dir, source_id=source["id"])
        assert len(exercises) == 18
        for subject in (1, 2, 3):
            numbers = sorted(e["exercise_number"] for e in exercises if e["subject"] == subject)
            assert numbers == [1, 2, 3, 4, 5, 6]


def test_letter_answers_match_step0(imported_bank):
    bank_dir, _, _ = imported_bank
    for name, expected in STEP0_LETTER_ANSWERS.items():
        source = next(s for s in list_sources(ADMIN, bank_dir) if s["filename"] == name)
        by_key = exercises_by_key(list_exercises(ADMIN, bank_dir, source_id=source["id"]))
        got = {
            key: ex["answer_letter"] for key, ex in by_key.items() if ex["answer_kind"] == "letter"
        }
        assert got == expected


def test_subject3_answers_are_images(imported_bank):
    bank_dir, _, _ = imported_bank
    for name in REQUIRED[:2]:
        source = next(s for s in list_sources(ADMIN, bank_dir) if s["filename"] == name)
        by_key = exercises_by_key(list_exercises(ADMIN, bank_dir, source_id=source["id"]))
        for number in range(1, 7):
            exercise = by_key[(3, number)]
            assert exercise["answer_kind"] == "image"
            assert exercise["answer_letter"] is None
            answer_file = exercise["answer_image_file"]
            assert answer_file
            assert not Path(answer_file).is_absolute()
            path = bank_dir / answer_file
            assert path.exists()
            with Image.open(path) as image:
                image.load()
                assert image.height > 50
                assert image.width > 100
        for subject in (1, 2):
            for number in range(1, 7):
                assert by_key[(subject, number)]["answer_image_file"] is None


def test_pitesti_has_18_exercises_and_zero_answers(imported_bank):
    bank_dir, summaries, _ = imported_bank
    summary = summaries["Simulare_Pitesti_2021.pdf"]
    assert summary.exercise_count == 18
    assert (summary.letter_answers, summary.image_answers, summary.no_answer) == (0, 0, 18)
    source = next(
        s for s in list_sources(ADMIN, bank_dir) if s["filename"] == "Simulare_Pitesti_2021.pdf"
    )
    exercises = list_exercises(ADMIN, bank_dir, source_id=source["id"])
    assert len(exercises) == 18
    for exercise in exercises:
        assert exercise["answer_kind"] is None
        assert exercise["answer_letter"] is None
        assert exercise["answer_image_file"] is None


def test_every_image_file_exists_and_opens(imported_bank):
    bank_dir, _, _ = imported_bank
    for source in list_sources(ADMIN, bank_dir):
        for exercise in list_exercises(ADMIN, bank_dir, source_id=source["id"]):
            assert exercise["images"]
            assert [image["part"] for image in exercise["images"]] == list(
                range(1, len(exercise["images"]) + 1)
            )
            for image_info in exercise["images"]:
                filename = image_info["filename"]
                assert not Path(filename).is_absolute()
                path = bank_dir / filename
                assert path.exists()
                assert image_info["page"] >= 1
                assert image_info["bbox_width"] > 0
                assert image_info["bbox_height"] > 0
                with Image.open(path) as image:
                    image.load()
                    assert image.width > 0
                    assert image.height > 0
            if exercise["answer_image_file"]:
                path = bank_dir / exercise["answer_image_file"]
                assert path.exists()
                with Image.open(path) as image:
                    image.load()


def test_multipage_exercises_have_multiple_parts(imported_bank):
    bank_dir, _, _ = imported_bank
    pitesti = next(
        s for s in list_sources(ADMIN, bank_dir) if s["filename"] == "Simulare_Pitesti_2021.pdf"
    )
    p_ex = exercises_by_key(list_exercises(ADMIN, bank_dir, source_id=pitesti["id"]))
    assert [i["page"] for i in p_ex[(2, 6)]["images"]] == [3, 4]
    assert [i["part"] for i in p_ex[(2, 6)]["images"]] == [1, 2]
    assert [i["page"] for i in p_ex[(3, 5)]["images"]] == [4, 5]
    model = next(s for s in list_sources(ADMIN, bank_dir) if s["filename"] == "Model_EN_2021.pdf")
    m_ex = exercises_by_key(list_exercises(ADMIN, bank_dir, source_id=model["id"]))
    assert len(m_ex[(1, 6)]["images"]) == 1


def test_originals_copied_and_samples_unchanged(imported_bank):
    bank_dir, _, hashes_before = imported_bank
    for name in REQUIRED:
        assert file_sha256(SAMPLES / name) == hashes_before[name]
        source = next(s for s in list_sources(ADMIN, bank_dir) if s["filename"] == name)
        original = bank_dir / source["original_path"]
        assert original.is_file()
        assert file_sha256(original) == source["sha256"] == hashes_before[name]


def test_reimport_same_file_does_not_duplicate(imported_bank, fresh_bank):
    name = "Model_EN_2021.pdf"
    first = import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    second = import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    assert first.already_imported is False
    assert second.already_imported is True
    assert second.source_id == first.source_id
    assert second.exercises_created == 0
    assert second.exercises_updated == 18
    assert second.exercises_kept_edited == 0
    assert len(list_sources(ADMIN, fresh_bank)) == 1
    assert len(list_exercises(ADMIN, fresh_bank)) == 18


def test_edited_exercise_survives_reimport(fresh_bank):
    name = "Model_EN_2021.pdf"
    import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    exercises = exercises_by_key(list_exercises(ADMIN, fresh_bank))
    target = exercises[(1, 1)]
    image_path = fresh_bank / target["images"][0]["filename"]
    image_hash = file_sha256(image_path)

    edited = edit_exercise(
        ADMIN,
        fresh_bank,
        target["id"],
        {
            "transcription_latex": r"a lui 1 + 1",
            "answer_letter": "z",
            "answer_kind": "letter",
        },
    )
    assert edited["edited_by_user"] == 1

    summary = import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    assert summary.exercises_kept_edited == 1
    assert summary.exercises_updated == 17

    after = read_exercise(ADMIN, fresh_bank, target["id"])
    assert after["edited_by_user"] == 1
    assert after["transcription_latex"] == r"a lui 1 + 1"
    assert after["answer_letter"] == "z"
    assert file_sha256(image_path) == image_hash


def test_orphaned_exercise_kept_on_reimport(fresh_bank, monkeypatch):
    name = "Model_EN_2021.pdf"
    import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    exercises = exercises_by_key(list_exercises(ADMIN, fresh_bank))
    dropped = exercises[(3, 6)]
    assert (fresh_bank / dropped["images"][0]["filename"]).exists()

    real_split = core.split_pdf

    def split_without_last_subject3(path, scale=3.0):
        result = real_split(path, scale=scale)
        result.exercises = [e for e in result.exercises if not (e.subject == 3 and e.number == 6)]
        return result

    monkeypatch.setattr(core, "split_pdf", split_without_last_subject3)
    monkeypatch.setattr(core, "_validate_split", lambda path, split: None)
    summary = import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    assert summary.exercises_kept_orphaned == 1
    assert summary.exercise_count == 17

    still_there = exercises_by_key(list_exercises(ADMIN, fresh_bank))
    assert len(still_there) == 18
    assert still_there[(3, 6)]["id"] == dropped["id"]
    assert (fresh_bank / dropped["images"][0]["filename"]).exists()


def test_reimport_removes_stale_answer_image(fresh_bank, monkeypatch):
    name = "Model_EN_2021.pdf"
    import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    target = exercises_by_key(list_exercises(ADMIN, fresh_bank))[(3, 6)]
    answer_path = fresh_bank / target["answer_image_file"]
    assert answer_path.exists()

    real_split = core.split_pdf

    def split_without_answer(path, scale=3.0):
        result = real_split(path, scale=scale)
        for exercise in result.exercises:
            if exercise.subject == 3 and exercise.number == 6:
                exercise.answer = None
        return result

    monkeypatch.setattr(core, "split_pdf", split_without_answer)
    import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)

    after = exercises_by_key(list_exercises(ADMIN, fresh_bank))[(3, 6)]
    assert after["answer_kind"] is None
    assert after["answer_image_file"] is None
    assert not answer_path.exists()


def test_split_failure_leaves_no_partial_bank(fresh_bank, monkeypatch):
    def fail(path, scale=3.0):
        raise RuntimeError("split failed")

    monkeypatch.setattr(core, "split_pdf", fail)
    with pytest.raises(RuntimeError):
        import_pdf(ADMIN, fresh_bank, SAMPLES / "Model_EN_2021.pdf", scale=SCALE)
    assert not fresh_bank.exists()


def test_unsupported_format_rejected_before_touching_bank(fresh_bank, monkeypatch):
    def empty_split(path, scale=3.0):
        return SplitResult(
            filename=Path(path).name,
            page_count=1,
            exam_pages=1,
            answer_key_pages=[],
            scale=scale,
            exercises=[],
        )

    monkeypatch.setattr(core, "split_pdf", empty_split)
    with pytest.raises(UnsupportedFormat):
        import_pdf(ADMIN, fresh_bank, SAMPLES / "Model_EN_2021.pdf", scale=SCALE)
    assert not fresh_bank.exists()


def test_cli_imports_directory_and_skips_bad_pdfs(tmp_path, capsys):
    folder = tmp_path / "pdfs"
    folder.mkdir()
    shutil.copyfile(SAMPLES / "Model_EN_2021.pdf", folder / "Model_EN_2021.pdf")
    (folder / "corrupt.pdf").write_text("not a pdf", encoding="utf-8")
    (folder / "notes.txt").write_text("ignored", encoding="utf-8")
    bank_dir = tmp_path / "bank"

    code = cli.main(["import", str(folder), "--bank", str(bank_dir), "--scale", str(SCALE)])
    out = capsys.readouterr().out
    assert code == 1
    assert "Importat: Model_EN_2021.pdf" in out
    assert "Eroare:" in out
    assert "corrupt.pdf" in out
    assert "Total: 2 fișiere, 1 importate, 1 erori, 18 exerciții" in out
    assert len(list_sources(ADMIN, bank_dir)) == 1
    assert len(list_exercises(ADMIN, bank_dir)) == 18


@pytest.mark.parametrize("name,expected_letters", NEW_SAMPLES_LETTER_ANSWERS.items())
def test_newer_samples_import_with_answers(name, expected_letters, fresh_bank):
    if not (SAMPLES / name).exists():
        pytest.skip(f"{name} is not present")
    summary = import_pdf(ADMIN, fresh_bank, SAMPLES / name, scale=SCALE)
    assert (summary.letter_answers, summary.image_answers, summary.no_answer) == (12, 6, 0)
    exercises = exercises_by_key(list_exercises(ADMIN, fresh_bank, source_id=summary.source_id))
    assert sorted(exercises) == [(s, n) for s in (1, 2, 3) for n in range(1, 7)]
    got_letters = {
        key: ex["answer_letter"] for key, ex in exercises.items() if ex["answer_kind"] == "letter"
    }
    assert got_letters == expected_letters
    for number in range(1, 7):
        exercise = exercises[(3, number)]
        assert exercise["answer_kind"] == "image"
        path = fresh_bank / exercise["answer_image_file"]
        assert path.exists()
        with Image.open(path) as image:
            image.load()
            assert image.height > 50
            assert image.width > 100
    for exercise in exercises.values():
        for image_info in exercise["images"]:
            with Image.open(fresh_bank / image_info["filename"]) as image:
                image.load()


def test_non_admin_cannot_import_or_edit(imported_bank):
    bank_dir, _, _ = imported_bank
    with pytest.raises(PermissionDenied):
        import_pdf(TEACHER, bank_dir, SAMPLES / "Model_EN_2021.pdf", scale=SCALE)
    exercise = list_exercises(ADMIN, bank_dir)[0]
    with pytest.raises(PermissionDenied):
        edit_exercise(TEACHER, bank_dir, exercise["id"], {"transcription_latex": "x"})


def test_cli_import_and_list(fresh_bank, capsys):
    assert cli.main(["import", str(SAMPLES / "Model_EN_2021.pdf"), "--bank", str(fresh_bank)]) == 0
    out = capsys.readouterr().out
    assert "Importat: Model_EN_2021.pdf" in out
    assert "Exerciții: 18" in out
    assert "12 litere, 6 imagini, 0 lipsă" in out

    assert cli.main(["list", "--bank", str(fresh_bank)]) == 0
    out = capsys.readouterr().out
    assert "Surse: 1" in out
    assert "Model_EN_2021.pdf" in out
    assert "Subiectul I" in out
    assert "Subiectul III" in out
    assert "18 exerciții" in out
