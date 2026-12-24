import numpy as np

from experiments.step0.split import (
    compact_image,
    parse_exam_pages,
    parse_letter_answers,
    subject_for_y,
)


def test_parse_exam_pages_without_key():
    assert parse_exam_pages(["SUBIECTUL I", "continuing"]) == ([0, 1], [])


def test_parse_exam_pages_with_key():
    texts = ["SUBIECTUL I", "more", "BAREM DE EVALUARE\nSUBIECTUL I"]
    assert parse_exam_pages(texts) == ([0, 1], [2])


def test_parse_letter_answers():
    texts = [
        "BAREM DE EVALUARE SI NOTARE\n"
        "SUBIECTUL I (30 de puncte)\n"
        "1. d) 5p\n2. b) 5p\n3. a) 5p\n"
        "SUBIECTUL al II-lea (30 de puncte)\n"
        "1. c) 5p\n2. a) 5p\n"
        "SUBIECTUL al III-lea (30 de puncte)\n"
        "1. a) Rezolvare\n"
    ]
    answers = parse_letter_answers(texts, [0])
    assert answers == {(1, 1): "d", (1, 2): "b", (1, 3): "a", (2, 1): "c", (2, 2): "a"}


def test_subject_for_y():
    headings = [(100.0, 1), (400.0, 2), (700.0, 3)]
    assert subject_for_y(50.0, 1, headings) == 1
    assert subject_for_y(200.0, 1, headings) == 1
    assert subject_for_y(450.0, 1, headings) == 2
    assert subject_for_y(800.0, 1, headings) == 3


def test_compact_image_trims_whitespace():
    arr = np.full((200, 200), 255, dtype=np.uint8)
    arr[20:40, 30:70] = 0
    img = compact_image(arr)
    assert img.width < 80
    assert img.height < 60
