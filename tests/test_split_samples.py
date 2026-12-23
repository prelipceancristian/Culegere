from pathlib import Path

import pytest
from PIL import Image

from experiments.step0.split import split_pdf

SAMPLES = Path("samples")
REQUIRED = [
    "IASI_V1_EN_subiect_test antrenament_.pdf",
    "Model_EN_2021.pdf",
    "Simulare_Pitesti_2021.pdf",
]
pytestmark = pytest.mark.skipif(
    not all((SAMPLES / name).exists() for name in REQUIRED),
    reason="sample PDFs are not present",
)


@pytest.fixture(scope="module")
def split_results(tmp_path_factory):
    out_root = tmp_path_factory.mktemp("split")
    results = {}
    for name in REQUIRED:
        results[name] = split_pdf(SAMPLES / name, out_root, scale=1.5)
    return results, out_root


def test_each_file_has_18_exercises(split_results):
    results, _ = split_results
    for name in REQUIRED:
        exercises = results[name]["exercises"]
        assert len(exercises) == 18
        subjects = [e["subject"] for e in exercises]
        assert subjects.count(1) == 6
        assert subjects.count(2) == 6
        assert subjects.count(3) == 6
        for subject in (1, 2, 3):
            numbers = sorted(e["number"] for e in exercises if e["subject"] == subject)
            assert numbers == [1, 2, 3, 4, 5, 6]


def test_letter_answers_match_key(split_results):
    results, _ = split_results
    expected = {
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
    for name, table in expected.items():
        exercises = results[name]["exercises"]
        got = {
            (e["subject"], e["number"]): e["answer"]["value"]
            for e in exercises
            if e["subject"] in (1, 2)
        }
        assert got == table


def test_no_key_file_has_empty_answers(split_results):
    results, _ = split_results
    exercises = results["Simulare_Pitesti_2021.pdf"]["exercises"]
    assert all(e["answer"] is None for e in exercises)


def test_multipage_edge_cases(split_results):
    results, _ = split_results
    pitesti = results["Simulare_Pitesti_2021.pdf"]["exercises"]
    s2_6 = next(e for e in pitesti if e["subject"] == 2 and e["number"] == 6)
    assert [i["page"] for i in s2_6["images"]] == [3, 4]
    s3_5 = next(e for e in pitesti if e["subject"] == 3 and e["number"] == 5)
    assert [i["page"] for i in s3_5["images"]] == [4, 5]
    model = results["Model_EN_2021.pdf"]["exercises"]
    s1_6 = next(e for e in model if e["subject"] == 1 and e["number"] == 6)
    assert len(s1_6["images"]) == 1


def test_subject3_answer_images_and_files(split_results):
    results, out_root = split_results
    for name in REQUIRED[:2]:
        exercises = results[name]["exercises"]
        folder = out_root / Path(name).stem
        assert (folder / "metadata.json").exists()
        for ex in exercises:
            if ex["subject"] == 3:
                assert ex["answer"]["type"] == "image"
                answer_path = folder / ex["answer"]["file"]
                assert answer_path.exists()
                with Image.open(answer_path) as answer_img:
                    assert answer_img.height > 50
                    assert answer_img.width > 100
        contacts = out_root / "contact-sheets" / f"{Path(name).stem}-contacts.pdf"
        assert contacts.exists()
        for ex in exercises:
            for img in ex["images"]:
                assert (folder / img["file"]).exists()
