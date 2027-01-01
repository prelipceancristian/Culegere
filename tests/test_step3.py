import io
import json
import sqlite3
import urllib.error
from email.message import Message
from pathlib import Path

import pytest
from PIL import Image

from culegere import ai, cli, core, enrichment, ingestion
from culegere.core import (
    ADMIN,
    Actor,
    EnrichmentConflict,
    ImportPlan,
    InvalidTypedFile,
    PermissionDenied,
    PlannedExercise,
    PlannedImage,
)
from culegere.db import SCHEMA_VERSION, Database, UnsupportedSchema

NOW = "2026-12-24T00:00:00+00:00"
G5_A = "A1.1.a.1"
G5_B = "A1.1.a.2"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.prompts = []
        self.images = []

    def complete(self, prompt, images=None):
        self.prompts.append(prompt)
        self.images.append(images)
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, Exception):
            raise response
        if isinstance(response, str):
            return ai.AIResult(response, 100, 50, 0.001)
        return ai.AIResult(json.dumps(response), 100, 50, 0.001)


@pytest.fixture
def bank(tmp_path):
    return tmp_path / "bank"


# --- schema and taxonomy ----------------------------------------------------


def test_fresh_bank_schema_v7_without_taxonomy_tables(bank):
    with Database(bank) as db:
        assert SCHEMA_VERSION == 7
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 7
        tables = {
            row[0] for row in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "units" not in tables
        assert "topics" not in tables
        assert "exercise_topics" in tables
        for missing in ("TAXONOMY_PATH", "_seed_taxonomy", "list_taxonomy", "get_topic"):
            assert not hasattr(db, missing)
        assert not hasattr(Database, "_seed_taxonomy")
    with Database(bank) as db:
        assert db.get_exercise_topics(1) == []


def test_taxonomy_is_file_first_and_old_file_is_gone():
    from culegere import taxonomy
    from culegere.db import Database as Db

    assert taxonomy.TAXONOMY_PATH.is_file()
    assert taxonomy.TAXONOMY_PATH.name == "taxonomy-v2.json"
    assert len(taxonomy.leaf_ids()) == 203
    assert not (taxonomy.TAXONOMY_PATH.parent / "taxonomy.json").exists()
    assert not hasattr(Db, "list_taxonomy")


def test_schema_version_1_is_rejected(tmp_path):
    bank_dir = tmp_path / "old-bank"
    bank_dir.mkdir()
    connection = sqlite3.connect(bank_dir / "culegere.sqlite3")
    connection.execute("PRAGMA user_version = 1")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedSchema) as excinfo:
        Database(bank_dir)
    assert "șterge" in str(excinfo.value).lower() or "reimport" in str(excinfo.value).lower()


def test_nullable_subject_and_position(bank):
    with Database(bank) as db:
        source_id = db.create_source(
            filename="scan.pdf",
            sha256="scan-sha",
            page_count=1,
            format="ai_pdf",
            original_path="originals/scan-sha.pdf",
            imported_at=NOW,
        )
        exercise_id = db.insert_exercise(
            source_id=source_id,
            position=1,
            section_label="Partea I",
            created_at=NOW,
            updated_at=NOW,
        )
        exercise = db.get_exercise(exercise_id)
        assert exercise["subject"] is None
        assert exercise["exercise_number"] is None
        assert exercise["position"] == 1
        assert exercise["section_label"] == "Partea I"


# --- AI validation ----------------------------------------------------------


def test_strip_fences_and_parse_json():
    assert ai.strip_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert ai.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ai.AIValidationError):
        ai.parse_json("not json")


def test_validate_segmentation_and_boxes():
    payload = {
        "exercises": [
            {
                "label": "1",
                "section_label": None,
                "bbox": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.2},
                "continues_previous": False,
            }
        ]
    }
    assert len(ai.validate_segmentation(payload, 1)) == 1
    bad = json.loads(json.dumps(payload))
    bad["exercises"][0]["bbox"]["width"] = 2.0
    with pytest.raises(ai.AIValidationError):
        ai.validate_segmentation(bad, 1)
    first_page_continuation = json.loads(json.dumps(payload))
    first_page_continuation["exercises"][0]["continues_previous"] = True
    with pytest.raises(ai.AIValidationError):
        ai.validate_segmentation(first_page_continuation, 1)


def test_validate_transcription_and_classification_batch():
    valid_ids = {G5_A, G5_B}
    validated = ai.validate_transcription(
        {"transcription_latex": "  Calculați 1 + 1  ", "choices": []}
    )
    assert validated["transcription_latex"] == "Calculați 1 + 1"
    assert validated["choices"] == []
    with pytest.raises(ai.AIValidationError):
        ai.validate_transcription({"transcription_latex": "", "choices": []})
    with pytest.raises(ai.AIValidationError):
        ai.validate_transcription({"transcription_latex": "x", "choices": "a) 1"})

    results, errors = ai.validate_classification_batch(
        {
            "results": [
                {"index": 0, "topic_ids": [G5_A, G5_A]},
                {"index": 1, "topic_ids": ["Z99"]},
            ]
        },
        valid_ids,
        [0, 1, 2],
    )
    assert results == {0: [G5_A]}
    assert set(errors) == {1, 2}
    with pytest.raises(ai.AIValidationError):
        ai.validate_classification_batch({"topic_ids": [G5_A]}, valid_ids, [0])


def test_estimate_cost():
    assert ai.estimate_cost(1_000_000, 1_000_000) == pytest.approx(0.60)


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_openrouter_client_retries_transient_and_not_auth(monkeypatch):
    monkeypatch.setattr(ai.time, "sleep", lambda _: None)
    calls = {"n": 0}

    def flaky_urlopen(request, timeout=0):
        calls["n"] += 1
        if calls["n"] < 2:
            raise urllib.error.URLError("temporary")
        payload = {
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        return _FakeResponse(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(ai.urllib.request, "urlopen", flaky_urlopen)
    client = ai.OpenRouterClient(api_key="test")
    result = client.complete("ping")
    assert result.content == '{"ok": true}'
    assert calls["n"] == 2
    assert result.cost_usd > 0

    calls["n"] = 0

    def auth_urlopen(request, timeout=0):
        calls["n"] += 1
        error = urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", Message(), io.BytesIO(b"nope")
        )
        raise error

    monkeypatch.setattr(ai.urllib.request, "urlopen", auth_urlopen)
    with pytest.raises(ai.AIResponseError):
        client.complete("ping")
    assert calls["n"] == 1


# --- typed import -----------------------------------------------------------


def test_typed_import_plan_and_search(bank):
    json_path = bank.parent / "exercises.json"
    json_path.write_text(
        json.dumps(
            [
                {
                    "text_latex": "Calculați $1+1$.",
                    "choices": ["a) 1", "b) 2"],
                    "section_label": "Partea I",
                },
                {"text_latex": "Rezolvați $x+1=2$."},
            ]
        ),
        encoding="utf-8",
    )
    summary = core.add_typed_source(ADMIN, bank, json_path)
    assert summary.exercise_count == 2
    source = core.list_sources(ADMIN, bank)[0]
    assert source["format"] == "typed"
    assert (bank / source["original_path"]).is_file()
    exercises = core.list_exercises(ADMIN, bank)
    assert [e["position"] for e in exercises] == [1, 2]
    assert exercises[0]["transcription_latex"] == "Calculați $1+1$."
    assert exercises[0]["section_label"] == "Partea I"
    assert json.loads(exercises[0]["choices_json"]) == ["a) 1", "b) 2"]
    found = core.search_exercises(ADMIN, bank, source_format="typed")
    assert [e["id"] for e in found] == [e["id"] for e in exercises]
    assert all(e["source_filename"] == "exercises.json" for e in found)
    # Same file skips duplicate import.
    again = core.add_typed_source(ADMIN, bank, json_path)
    assert again.already_imported
    assert len(core.list_exercises(ADMIN, bank)) == 2


def test_invalid_typed_json_leaves_bank_empty(bank, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps([{"choices": ["a"]}]), encoding="utf-8")
    with pytest.raises(InvalidTypedFile):
        core.add_typed_source(ADMIN, bank, path)
    assert not bank.exists() or core.list_sources(ADMIN, bank) == []
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(InvalidTypedFile):
        core.add_typed_source(ADMIN, bank, path)
    with pytest.raises(PermissionDenied):
        core.add_typed_source(Actor("teacher"), bank, path)


def test_save_enrichment_topics_and_edit_protection(bank, tmp_path):
    path = tmp_path / "e.json"
    path.write_text(json.dumps([{"text_latex": "1+1"}]), encoding="utf-8")
    summary = core.add_typed_source(ADMIN, bank, path)
    exercise = core.list_exercises(ADMIN, bank)[0]
    saved = core.save_enrichment(ADMIN, bank, exercise["id"], "1+1", [], [G5_A, G5_B])
    assert saved["topic_ids"] == sorted([G5_A, G5_B])
    assert core.read_exercise(ADMIN, bank, exercise["id"])["transcription_latex"] == "1+1"
    with pytest.raises(ValueError):
        core.save_enrichment(ADMIN, bank, exercise["id"], "x", [], ["Z99"])
    with pytest.raises(ValueError):
        core.save_enrichment(ADMIN, bank, exercise["id"], "x", [], [])
    with pytest.raises(EnrichmentConflict):
        core.edit_exercise(ADMIN, bank, exercise["id"], {"transcription_latex": "manual"})
        core.save_enrichment(ADMIN, bank, exercise["id"], "ai", [], [G5_A])
    with pytest.raises(PermissionDenied):
        core.save_enrichment(Actor("teacher"), bank, exercise["id"], "x", [], [G5_A])
    assert summary.source_id == exercise["source_id"]


def test_search_filters_and_hidden(bank, tmp_path):
    path = tmp_path / "e.json"
    path.write_text(
        json.dumps([{"text_latex": "text 1"}, {"text_latex": "text 2"}]),
        encoding="utf-8",
    )
    core.add_typed_source(ADMIN, bank, path)
    exercises = core.list_exercises(ADMIN, bank)
    core.save_enrichment(ADMIN, bank, exercises[0]["id"], "text 1", [], [G5_A])
    core.save_enrichment(ADMIN, bank, exercises[1]["id"], "text 2", [], [G5_B])
    assert len(core.search_exercises(ADMIN, bank, topic_id=G5_A)) == 1
    assert len(core.search_exercises(ADMIN, bank, grade=5)) == 2
    assert len(core.search_exercises(ADMIN, bank, grade=6)) == 0
    assert len(core.search_exercises(ADMIN, bank, source_format="typed")) == 2
    core.hide_exercise(ADMIN, bank, exercises[0]["id"])
    assert len(core.search_exercises(ADMIN, bank)) == 1
    assert len(core.search_exercises(ADMIN, bank, include_hidden=True)) == 2
    with pytest.raises(ValueError):
        core.search_exercises(ADMIN, bank, topic_id="Z99")


# --- enrichment and image plans --------------------------------------------


def _image_plan() -> ImportPlan:
    image = Image.new("RGB", (100, 50), "white")
    return ImportPlan(
        source_hash="image-sha",
        filename="image.pdf",
        page_count=1,
        format="ai_pdf",
        exercises=[
            PlannedExercise(
                position=1,
                images=[PlannedImage(1, 0, 0, 100, 50, image)],
            )
        ],
    )


def test_enrichment_image_and_typed_with_fake_client(bank, tmp_path):
    core.commit_plan(ADMIN, bank, _image_plan())
    path = tmp_path / "t.json"
    path.write_text(json.dumps([{"text_latex": "1+1"}]), encoding="utf-8")
    core.add_typed_source(ADMIN, bank, path)
    exercises = core.list_exercises(ADMIN, bank)
    image_exercise = next(e for e in exercises if e["images"])
    typed_exercise = next(e for e in exercises if not e["images"])
    fake = FakeClient(
        [
            {"transcription_latex": "Transcriere imagine", "choices": ["a) 1"]},
            {
                "results": [
                    {"index": 0, "topic_ids": [G5_A]},
                    {"index": 1, "topic_ids": [G5_B]},
                ]
            },
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 2
    assert summary.failed == 0
    assert summary.cost_usd == pytest.approx(0.002)
    image_after = core.read_exercise(ADMIN, bank, image_exercise["id"])
    typed_after = core.read_exercise(ADMIN, bank, typed_exercise["id"])
    assert image_after["transcription_latex"] == "Transcriere imagine"
    assert json.loads(image_after["choices_json"]) == ["a) 1"]
    assert image_after["topic_ids"] == [G5_A]
    assert typed_after["topic_ids"] == [G5_B]
    assert typed_after["transcription_latex"] == "1+1"
    calls = Database(bank).list_ai_calls()
    assert [call["operation"] for call in calls] == ["transcribe", "classify"]
    assert calls[0]["exercise_id"] == image_exercise["id"]
    assert calls[0]["status"] == "ok"
    assert calls[1]["exercise_id"] is None
    assert calls[1]["status"] == "ok"
    # Transcribe sends the image and no taxonomy catalog; classify is text-only.
    catalog = ai.build_taxonomy_catalog(core.list_taxonomy(ADMIN, bank))
    assert catalog not in fake.prompts[0]
    assert "topic_ids" not in fake.prompts[0]
    assert fake.prompts[1].count(catalog) == 1
    assert len(fake.images[0]) == 1
    assert fake.images[1] is None
    # Completed exercises are skipped unless forced.
    again = enrichment.enrich_exercises(ADMIN, bank, client=FakeClient([]))
    assert again.enriched == 0
    assert again.skipped_completed == 2
    assert fake.calls == 2


def test_enrichment_skips_edited_and_hidden_and_respects_cost(bank, tmp_path):
    path = tmp_path / "t.json"
    path.write_text(
        json.dumps([{"text_latex": "1"}, {"text_latex": "2"}, {"text_latex": "3"}]),
        encoding="utf-8",
    )
    core.add_typed_source(ADMIN, bank, path)
    exercises = core.list_exercises(ADMIN, bank)
    core.edit_exercise(ADMIN, bank, exercises[0]["id"], {"transcription_latex": "manual"})
    core.hide_exercise(ADMIN, bank, exercises[1]["id"])
    fake = FakeClient([{"results": [{"index": 0, "topic_ids": [G5_A]}]}])
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 1
    assert summary.skipped_edited == 1
    assert fake.calls == 1
    assert core.read_exercise(ADMIN, bank, exercises[0]["id"])["topic_ids"] == []
    assert core.read_exercise(ADMIN, bank, exercises[1]["id"])["topic_ids"] == []
    assert core.read_exercise(ADMIN, bank, exercises[2]["id"])["topic_ids"]
    limited = enrichment.enrich_exercises(
        ADMIN,
        bank,
        client=FakeClient([]),
        force=True,
        max_cost=0.0,
    )
    assert limited.stopped_at_cost_limit
    assert limited.enriched == 0


def test_enrichment_logs_error_and_continues(bank, tmp_path):
    path = tmp_path / "t.json"
    path.write_text(json.dumps([{"text_latex": "1"}, {"text_latex": "2"}]), encoding="utf-8")
    core.add_typed_source(ADMIN, bank, path)
    fake = FakeClient(["not json", {"results": [{"index": 0, "topic_ids": [G5_A]}]}])
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake, batch_size=1)
    assert summary.failed == 1
    assert summary.enriched == 1
    logs = Database(bank).list_ai_calls()
    assert logs[0]["status"] == "error"
    assert logs[0]["exercise_id"] is None
    assert logs[1]["status"] == "ok"
    first_id = core.list_exercises(ADMIN, bank)[0]["id"]
    assert core.read_exercise(ADMIN, bank, first_id)["topic_ids"] == []


# --- AI ingestion plan ------------------------------------------------------


def _pdf(path: Path, pages: int = 2) -> Path:
    images = [Image.new("RGB", (600, 800), "white") for _ in range(pages)]
    images[0].save(path, save_all=True, append_images=images[1:])
    return path


def test_ai_segmentation_plan_commit_cache_and_continuation(bank, tmp_path):
    pdf_path = _pdf(tmp_path / "old.pdf")
    responses = [
        {
            "exercises": [
                {
                    "label": "1",
                    "section_label": "Partea I",
                    "bbox": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.3},
                    "continues_previous": False,
                }
            ]
        },
        {
            "exercises": [
                {
                    "label": "1",
                    "section_label": "Partea I",
                    "bbox": {"x": 0.1, "y": 0.05, "width": 0.8, "height": 0.2},
                    "continues_previous": True,
                },
                {
                    "label": "2",
                    "section_label": "Partea I",
                    "bbox": {"x": 0.1, "y": 0.5, "width": 0.8, "height": 0.3},
                    "continues_previous": False,
                },
            ]
        },
    ]
    fake = FakeClient(responses)
    plan = ingestion.plan_pdf(ADMIN, bank, pdf_path, scale=1.0, client=fake)
    assert plan.format == "ai_pdf"
    assert not plan.needs_review
    assert len(plan.exercises) == 2
    assert [len(e.images) for e in plan.exercises] == [2, 1]
    # No source yet even though AI calls were logged.
    assert core.list_sources(ADMIN, bank) == []
    assert len(Database(bank).list_ai_calls()) == 2
    summary = core.commit_plan(ADMIN, bank, plan)
    assert summary.exercise_count == 2
    exercises = core.list_exercises(ADMIN, bank)
    assert [e["position"] for e in exercises] == [1, 2]
    assert [len(e["images"]) for e in exercises] == [2, 1]
    assert all(e["subject"] is None for e in exercises)
    assert exercises[0]["section_label"] == "Partea I"
    for exercise in exercises:
        assert all((bank / img["filename"]).is_file() for img in exercise["images"])
    # Same PDF is now skipped without calling AI again.
    again = ingestion.plan_pdf(ADMIN, bank, pdf_path, scale=1.0, client=fake)
    assert again.already_imported
    assert fake.calls == 2
    # Fresh bank reuses the page cache.
    other_bank = tmp_path / "other-bank"
    plan2 = ingestion.plan_pdf(ADMIN, other_bank, pdf_path, scale=1.0, client=fake, cache_dir=bank)
    assert len(plan2.exercises) == 2
    assert fake.calls == 2


def test_ai_segmentation_invalid_page_leaves_no_source(bank, tmp_path):
    pdf_path = _pdf(tmp_path / "old.pdf")
    fake = FakeClient(
        [
            {"exercises": []},
            {"exercises": [{"bbox": {"x": 0.9, "y": 0.9, "width": 0.5, "height": 0.5}}]},
        ]
    )
    with pytest.raises(ai.AIValidationError):
        ingestion.plan_pdf(ADMIN, bank, pdf_path, scale=1.0, client=fake)
    assert core.list_sources(ADMIN, bank) == []
    logs = Database(bank).list_ai_calls()
    assert [log["status"] for log in logs] == ["ok", "error"]


def test_ai_segmentation_cost_limit(bank, tmp_path):
    pdf_path = _pdf(tmp_path / "old.pdf")
    fake = FakeClient(
        [
            {
                "exercises": [
                    {
                        "bbox": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.2},
                    }
                ]
            }
        ]
    )
    with pytest.raises(ai.CostLimitExceeded):
        ingestion.plan_pdf(ADMIN, bank, pdf_path, scale=1.0, client=fake, max_cost=0.0)
    assert fake.calls == 0


# --- CLI and web ------------------------------------------------------------


def test_cli_import_typed_search_and_missing_key(bank, tmp_path, capsys, monkeypatch):
    path = tmp_path / "ex.json"
    path.write_text(json.dumps([{"text_latex": "1+1"}]), encoding="utf-8")
    assert cli.main(["import-typed", str(path), "--bank", str(bank)]) == 0
    out = capsys.readouterr().out
    assert "Importat: ex.json" in out
    assert "Exerciții: 1" in out
    assert cli.main(["search", "--bank", str(bank), "--format", "typed"]) == 0
    out = capsys.readouterr().out
    assert "[ex.json]" in out
    assert "1+1" in out
    assert cli.main(["search", "--bank", str(bank), "--topic", "Z99"]) == 1
    assert "Eroare:" in capsys.readouterr().out
    monkeypatch.setattr(ai, "get_api_key", lambda: None)
    assert cli.main(["enrich", "--bank", str(bank)]) == 1
    assert "Eroare:" in capsys.readouterr().out
    assert cli.main(["import-typed", str(path), "--bank", str(bank), "--enrich"]) == 1
    assert "Eroare:" in capsys.readouterr().out
    assert cli.main(["import", str(path), "--bank", str(bank), "--enrich"]) == 1
    assert "Eroare:" in capsys.readouterr().out


def test_web_pages_for_typed_and_topics(bank, tmp_path, login):
    from fastapi.testclient import TestClient

    from culegere.webapp import create_app

    path = tmp_path / "ex.json"
    path.write_text(json.dumps([{"text_latex": "Calculați $1+1$."}]), encoding="utf-8")
    core.add_typed_source(ADMIN, bank, path)
    exercise = core.list_exercises(ADMIN, bank)[0]
    core.save_enrichment(ADMIN, bank, exercise["id"], "Calculați $1+1$.", [], [G5_A])
    core.create_admin("admin", "password", bank)
    client = TestClient(create_app(bank))
    login(client)
    source_page = client.get("/sources/1")
    assert source_page.status_code == 200
    assert "Exerciții" in source_page.text
    assert "Reuniunea și intersecția mulțimilor finite" in source_page.text
    exercise_page = client.get(f"/sources/1/exercises/{exercise['id']}")
    assert exercise_page.status_code == 200
    assert "Exercițiul 1" in exercise_page.text
    assert "Calculați $1+1$." in exercise_page.text
    assert "Reuniunea și intersecția mulțimilor finite" in exercise_page.text
    assert "/static/katex/katex.min.js" in exercise_page.text
    assert "renderMathInElement" in exercise_page.text
    assert client.get("/static/katex/katex.min.js").status_code == 200
    assert client.get("/static/katex/katex.min.css").status_code == 200


def test_lan_mode_sets_host_and_prints_link(tmp_path, monkeypatch, capsys):
    import culegere.webapp as webapp

    calls = {}

    def fake_run(app, host, port):
        calls["host"] = host
        calls["port"] = port

    core.create_admin("admin", "password", tmp_path / "bank")
    monkeypatch.setattr(webapp, "_lan_ip", lambda: "192.168.1.23")
    monkeypatch.setattr(webapp.uvicorn, "run", fake_run)
    webapp.main(["--bank", str(tmp_path / "bank"), "--lan", "--port", "8123"])
    assert calls == {"host": "0.0.0.0", "port": 8123}
    assert "http://192.168.1.23:8123/" in capsys.readouterr().out
