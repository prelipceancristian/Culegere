import numpy as np

from culegere.splitter import _border_mask, _run_bounds, parse_exam_pages, parse_letter_answers


def test_parse_exam_pages_without_key():
    assert parse_exam_pages(["SUBIECTUL I", "continuing"]) == ([0, 1], [])


def test_parse_exam_pages_with_key():
    texts = ["SUBIECTUL I", "more", "BAREM DE EVALUARE\nSUBIECTUL I"]
    assert parse_exam_pages(texts) == ([0, 1], [2])


def test_parse_letter_answers_with_and_without_parenthesis():
    text = (
        "BAREM DE EVALUARE SI NOTARE\n"
        "SUBIECTUL I ȘI SUBIECTUL al II-lea:\n"
        "• Se punctează doar rezultatul.\n"
        "SUBIECTUL I (30 de puncte)\n"
        "1. c 5p\n2. a 5p\n"
        "SUBIECTUL al II-lea (30 de puncte)\n"
        "1. d) 5p\n2. b) 5p\n"
        "SUBIECTUL al III-lea (30 de puncte)\n"
        "1. Rezolvare 2. a)\n"
    )
    answers = parse_letter_answers([text], [0])
    assert answers == {(1, 1): "c", (1, 2): "a", (2, 1): "d", (2, 2): "b"}


def test_border_mask_and_run_bounds():
    dark = np.zeros((100, 40), dtype=bool)
    dark[10:30, 5] = True
    dark[10:30, 35] = True
    dark[50:70, 5] = True  # left border only: not a table border
    mask = _border_mask(dark, 5, 35, unit=0.5)
    assert mask[10:30].all()
    assert not mask[50:70].any()
    assert _run_bounds(mask, 15, gap_tol=2) == (10, 29)
    assert _run_bounds(mask, 60, gap_tol=2) is None
