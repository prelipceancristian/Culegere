from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from culegere import core
from culegere.core import ADMIN, Actor
from culegere.db import Database
from culegere.webapp import create_app

SAMPLE = Path("samples/manuals/matematica-8-2025.pdf")
needs_sample = pytest.mark.skipif(not SAMPLE.is_file(), reason="manual sample is not present")
NOW = "2026-12-24T00:00:00+00:00"


def _make_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source_a = db.create_source(
            filename="a.pdf",
            sha256="sha-a",
            page_count=1,
            format="typed",
            original_path="originals/sha-a.pdf",
            imported_at=NOW,
        )
        source_b = db.create_source(
            filename="manual.pdf",
            sha256="sha-b",
            page_count=1,
            format="manual",
            original_path="originals/sha-b.pdf",
            imported_at=NOW,
        )
        first = db.insert_exercise(source_id=source_a, position=1, created_at=NOW, updated_at=NOW)
        second = db.insert_exercise(source_id=source_a, position=2, created_at=NOW, updated_at=NOW)
        third = db.insert_exercise(
            source_id=source_b,
            position=1,
            section_label="1.1 Probleme propuse",
            number_label="1",
            created_at=NOW,
            updated_at=NOW,
        )
        fourth = db.insert_exercise(
            source_id=source_b,
            position=2,
            section_label="1.1 Autoevaluare",
            number_label="1",
            created_at=NOW,
            updated_at=NOW,
        )
        db.replace_exercise_topics(first, ["A3.1.a.1", "A1.2.b.1.2"])
        db.replace_exercise_topics(second, ["A1.2.b.1.2"])
        db.replace_exercise_topics(third, ["A3.1.a.1"])
        db.replace_exercise_topics(fourth, ["A1.1.a.1"])
        db.update_exercise_fields(second, {"hidden": 1, "updated_at": NOW})
    core.create_admin("admin", "password", bank)
    return bank


def test_core_list_exercises_by_topics(tmp_path):
    bank = _make_bank(tmp_path)
    found = core.list_exercises_by_topics(ADMIN, bank, ["A3.1.a.1", "A1.2.b.1.2"])
    assert [exercise["id"] for exercise in found] == [1, 3]
    assert all(exercise["hidden"] == 0 for exercise in found)
    visible_teacher = core.list_exercises_by_topics(
        Actor("teacher"), bank, ["A3.1.a.1", "A1.2.b.1.2"]
    )
    assert [exercise["id"] for exercise in visible_teacher] == [1, 3]
    with_hidden = core.list_exercises_by_topics(
        ADMIN, bank, ["A3.1.a.1", "A1.2.b.1.2"], include_hidden=True
    )
    assert [exercise["id"] for exercise in with_hidden] == [1, 2, 3]
    assert core.list_exercises_by_topics(ADMIN, bank, []) == []
    with pytest.raises(ValueError):
        core.list_exercises_by_topics(ADMIN, bank, ["Z99"])


def test_picker_page_lists_all_topics(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/personalised")
    assert response.status_code == 200
    text = response.text
    from culegere import taxonomy

    nodes = taxonomy.nodes()
    assert text.count('name="topics"') == len(nodes)
    # Every node is selectable: leaves and generic group levels alike.
    for node in (nodes[0], taxonomy.by_id("A1.2.b"), taxonomy.by_id("A1.2.b.1.1")):
        assert f'value="{node["id"]}"' in text
    for label in ("clasa a V-a", "clasa a VI-a", "clasa a VII-a", "clasa a VIII-a"):
        assert label in text
    assert "Algebră" in text
    assert "Geometrie" in text
    assert "Reuniunea și intersecția mulțimilor finite" in text
    assert "Alege cel puțin o temă sau o clasă." in text
    assert 'name="exercises"' not in text
    assert 'href="/sheets/personalised"' in text
    assert "Fișe personalizate" in text
    assert client.get("/sources").text.count('href="/sheets/personalised"') == 1


def test_picker_lists_deduplicated_matches_and_skips_hidden(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/personalised?topics=A3.1.a.1&topics=A1.2.b.1.2")
    assert response.status_code == 200
    text = response.text
    assert text.count('name="exercises"') == 2
    assert 'name="exercises" value="1"' in text
    assert 'name="exercises" value="3"' in text
    assert 'name="exercises" value="2"' not in text
    assert 'value="A3.1.a.1" checked' in text
    assert 'value="A1.2.b.1.2" checked' in text
    assert "1.1 Probleme propuse · Exercițiul 1" in text
    assert "manual.pdf" in text
    assert "a.pdf" in text
    assert "Adunarea, scăderea și desfacerea parantezelor" in text
    assert "Calculul c.m.m.d.c." in text

    no_match = client.get("/sheets/personalised?topics=A1.1.a.2")
    assert no_match.status_code == 200
    assert "Niciun exercițiu găsit pentru temele alese." in no_match.text
    assert client.get("/sheets/personalised?topics=Z99").status_code == 400


def test_sheet_page_renders_chosen_exercises_in_bank_order(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/personalised/sheet?exercises=3&exercises=1")
    assert response.status_code == 200
    text = response.text
    assert "Sursa: a.pdf" in text
    assert "Sursa: manual.pdf · 1.1 Probleme propuse" in text
    assert text.index("Sursa: a.pdf") < text.index("Sursa: manual.pdf")
    assert "Tipărește" in text
    assert "window.print()" in text
    assert "page-break-inside: avoid" in text
    assert "@media print" in text
    assert 'name="topics"' not in text

    skipped = client.get("/sheets/personalised/sheet?exercises=1&exercises=2&exercises=9999")
    assert skipped.status_code == 200
    assert "Sursa: a.pdf" in skipped.text
    assert skipped.text.count('<div class="sheet-exercise">') == 1

    empty = client.get("/sheets/personalised/sheet?exercises=2&exercises=9999&exercises=x")
    assert empty.status_code == 200
    assert "Nicio selecție validă." in empty.text
    assert 'href="/sheets/personalised"' in empty.text


@needs_sample
def test_manual_personalised_flow_with_sample(tmp_path, login):
    bank = tmp_path / "bank"
    summary = core.import_manual(ADMIN, bank, SAMPLE, "1.1", scale=0.2, topic_ids=["A3.1.a.1"])
    exercises = core.list_exercises(ADMIN, bank, source_id=summary.source_id)
    assert len(exercises) == 13
    first = exercises[0]
    core.save_enrichment(
        ADMIN, bank, first["id"], "Transcriere $x^2$", [], ["A3.1.a.1", "A1.2.b.1.2"]
    )
    core.create_admin("admin", "password", bank)
    client = TestClient(create_app(bank))
    login(client)

    match = client.get("/sheets/personalised?topics=A3.1.a.1&topics=A1.2.b.1.2")
    assert match.status_code == 200
    assert match.text.count('name="exercises"') == 13
    assert "matematica-8-2025.pdf" in match.text
    assert "1.1 Probleme propuse · Exercițiul 4" in match.text
    assert "1.1 Autoevaluare · Exercițiul 1" in match.text

    core.hide_exercise(ADMIN, bank, exercises[3]["id"], True)
    hidden_match = client.get("/sheets/personalised?topics=A3.1.a.1&topics=A1.2.b.1.2")
    assert hidden_match.text.count('name="exercises"') == 12
    assert f'name="exercises" value="{exercises[3]["id"]}"' not in hidden_match.text
    core.hide_exercise(ADMIN, bank, exercises[3]["id"], False)

    fourth = exercises[3]
    ae_first = next(
        e
        for e in exercises
        if e["section_label"] == "1.1 Autoevaluare" and e["number_label"] == "1"
    )
    sheet = client.get(
        f"/sheets/personalised/sheet?exercises={ae_first['id']}&exercises={fourth['id']}"
    )
    assert sheet.status_code == 200
    assert "Sursa: matematica-8-2025.pdf · 1.1 Probleme propuse" in sheet.text
    assert "Sursa: matematica-8-2025.pdf · 1.1 Autoevaluare" in sheet.text
    assert fourth["images"][0]["filename"] in sheet.text
    assert ae_first["images"][0]["filename"] in sheet.text
    assert sheet.text.index(fourth["images"][0]["filename"]) < sheet.text.index(
        ae_first["images"][0]["filename"]
    )
    core.hide_exercise(ADMIN, bank, fourth["id"], True)
    hidden_sheet = client.get(
        f"/sheets/personalised/sheet?exercises={fourth['id']}&exercises={ae_first['id']}"
    )
    assert hidden_sheet.status_code == 200
    assert "Tipărește" in hidden_sheet.text
    assert fourth["images"][0]["filename"] not in hidden_sheet.text
    assert ae_first["images"][0]["filename"] in hidden_sheet.text
