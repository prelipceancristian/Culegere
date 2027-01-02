"""Step 20: taxonomy v2 — file-first taxonomy, leaf grades, schema v7."""

from __future__ import annotations

import inspect
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from culegere import ai, chat, cli, core, enrichment, generation, taxonomy
from culegere.core import ADMIN
from culegere.db import SCHEMA_VERSION, Database, UnsupportedSchema
from culegere.webapp import create_app

NOW = "2026-12-24T00:00:00+00:00"
GROUP = "A1.2.b"
GROUP_LEAVES = [
    "A1.2.b.1.1",
    "A1.2.b.1.2",
    "A1.2.b.1.3",
    "A1.2.b.1.4",
    "A1.2.b.2.1",
    "A1.2.b.2.2",
    "A1.2.b.2.3",
]
LEAF_G5 = "A1.1.a.1"
LEAF_G5_OTHER = "A1.1.a.2"
LEAF_G6 = "A1.2.b.1.1"
LEAF_G8 = "A3.1.a.1"
SAMPLE = Path("samples/manuals/matematica-8-2025.pdf")
needs_sample = pytest.mark.skipif(not SAMPLE.is_file(), reason="manual sample is not present")


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.prompts = []

    def complete(self, prompt, images=None):
        self.prompts.append(prompt)
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, str):
            return ai.AIResult(response, 100, 50, 0.001)
        return ai.AIResult(json.dumps(response), 100, 50, 0.001)

    def chat(self, messages, tools=None, model=None):
        self.prompts.append(messages[0]["content"])
        response = self.responses[self.calls]
        self.calls += 1
        return ai.AIResult(json.dumps(response), 100, 50, 0.001)


# --- taxonomy module --------------------------------------------------------


def test_taxonomy_loads_file_with_203_unique_leaf_ids():
    assert taxonomy.TAXONOMY_PATH.name == "taxonomy-v2.json"
    nodes = taxonomy.nodes()
    leaf_ids = taxonomy.leaf_ids()
    assert isinstance(leaf_ids, set)
    assert len(leaf_ids) == 203
    assert len(taxonomy.leaves()) == 203
    assert len([node for node in nodes if node["is_leaf"]]) == 203
    assert len(nodes) == len({node["id"] for node in nodes})
    raw = json.loads(taxonomy.TAXONOMY_PATH.read_text(encoding="utf-8"))

    def collect_leaves(item: dict, child_keys: tuple[str, ...]) -> list[dict]:
        if not child_keys:
            return [item]
        key = child_keys[0]
        children = item.get(key)
        if children:
            leaves: list[dict] = []
            for child in children:
                leaves.extend(collect_leaves(child, child_keys[1:]))
            return leaves
        return [item]

    json_leaves = []
    for area in raw["areas"]:
        for domain in area["domains"]:
            for subdomain in domain["subdomains"]:
                for micro in subdomain["micro_topics"]:
                    for sub_item in micro["sub_items"]:
                        details = sub_item.get("details")
                        if details:
                            json_leaves.extend(details)
                        else:
                            json_leaves.append(sub_item)
    assert len(json_leaves) == 203
    for leaf in json_leaves:
        assert leaf["grade"] in (5, 6, 7, 8), leaf["id"]
        node = taxonomy.by_id(leaf["id"])
        assert node is not None
        assert node["is_leaf"] and node["grade"] == leaf["grade"]
    assert {leaf["id"] for leaf in json_leaves} == leaf_ids


def test_taxonomy_derives_hierarchy_from_tree_not_codes(tmp_path, monkeypatch):
    raw = json.loads(taxonomy.TAXONOMY_PATH.read_text(encoding="utf-8"))

    def rename(item: dict, old: str, new: str) -> None:
        if item.get("id") == old:
            item["id"] = new
        for value in item.values():
            if isinstance(value, list):
                for child in value:
                    if isinstance(child, dict):
                        rename(child, old, new)

    rename(raw, GROUP, "grp-alpha")
    rename(raw, "A1.2.b.1.1", "leaf-one")
    path = tmp_path / "taxonomy.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(taxonomy, "TAXONOMY_PATH", path)
    taxonomy._load.cache_clear()
    try:
        group = taxonomy.by_id("grp-alpha")
        assert group is not None
        # Level, parent, sibling position and grade roll-up come from the tree,
        # even though the IDs no longer encode them.
        assert group["level"] == 4
        assert group["parent_id"] == "A1.2"
        assert group["position"] == 1
        assert group["is_leaf"] is False
        assert group["grade"] is None
        assert group["grades"] == (6, 6)
        assert taxonomy.descendant_leaf_ids("grp-alpha") == [
            "leaf-one",
            "A1.2.b.1.2",
            "A1.2.b.1.3",
            "A1.2.b.1.4",
            "A1.2.b.2.1",
            "A1.2.b.2.2",
            "A1.2.b.2.3",
        ]
        leaf = taxonomy.by_id("leaf-one")
        assert leaf is not None
        assert leaf["level"] == 6
        assert leaf["is_leaf"] is True
        assert leaf["grade"] == 6
        assert taxonomy.leaf_grade("leaf-one") == 6
        assert taxonomy.is_leaf("leaf-one")
        assert taxonomy.is_node("grp-alpha")
        assert taxonomy.is_node("A1.2.b") is False
        assert taxonomy.grade_range("A") == (5, 8)
    finally:
        monkeypatch.undo()
        taxonomy._load.cache_clear()


def test_taxonomy_lookup_and_rollup_semantics():
    assert len(taxonomy.nodes()) == 353
    group = taxonomy.by_id(GROUP)
    assert group == {
        "id": GROUP,
        "name": "C.m.m.d.c. și c.m.m.m.c.",
        "parent_id": "A1.2",
        "level": 4,
        "position": 1,
        "is_leaf": False,
        "grade": None,
        "grades": (6, 6),
    }
    assert taxonomy.by_id("nope") is None
    assert [child["id"] for child in taxonomy.children(GROUP)] == ["A1.2.b.1", "A1.2.b.2"]
    assert taxonomy.children(LEAF_G5) == []
    assert taxonomy.children("nope") == []
    assert taxonomy.descendant_leaf_ids(GROUP) == GROUP_LEAVES
    assert taxonomy.descendant_leaf_ids(LEAF_G5) == [LEAF_G5]
    assert taxonomy.descendant_leaf_ids("nope") == []
    subdomain_leaves = taxonomy.descendant_leaf_ids("A1.2")
    assert subdomain_leaves[:3] == ["A1.2.a.1", "A1.2.a.2", "A1.2.a.3"]
    assert all(leaf_id in subdomain_leaves for leaf_id in GROUP_LEAVES)
    assert taxonomy.is_node(GROUP) and not taxonomy.is_leaf(GROUP)
    assert taxonomy.is_node(LEAF_G5) and taxonomy.is_leaf(LEAF_G5)
    assert not taxonomy.is_node("nope") and not taxonomy.is_leaf("nope")
    assert taxonomy.leaf_grade(LEAF_G5) == 5
    assert taxonomy.leaf_grade(GROUP) is None
    assert taxonomy.leaf_grade("nope") is None
    assert taxonomy.grade_range(LEAF_G5) == (5, 5)
    assert taxonomy.grade_range(GROUP) == (6, 6)
    assert taxonomy.grade_range("nope") is None
    assert taxonomy.display_name(LEAF_G5) == "Reuniunea și intersecția mulțimilor finite"
    assert taxonomy.display_name("STALE") == "STALE"


def test_taxonomy_leaf_grades_and_grade_filters():
    grades = {grade: taxonomy.leaf_ids_for_grade(grade) for grade in (5, 6, 7, 8)}
    assert all(grades.values())
    assert sum(len(ids) for ids in grades.values()) == 203
    assert set().union(*[set(ids) for ids in grades.values()]) == taxonomy.leaf_ids()
    for grade, ids in grades.items():
        assert all(taxonomy.leaf_grade(leaf_id) == grade for leaf_id in ids)
    assert LEAF_G5 in grades[5]
    assert LEAF_G6 in grades[6]
    assert "A1.4.a.1" in grades[7]
    assert LEAF_G8 in grades[8]
    # Appendix overrides: integers are grade 6, fractions and decimals grade 5.
    assert taxonomy.leaf_grade("A1.3.a.1.1") == 6
    assert taxonomy.leaf_grade("A1.3.a.2.1") == 5
    assert taxonomy.leaf_grade("A1.3.a.3.1") == 5
    assert taxonomy.grade_range("A1.3.a") == (5, 6)
    assert taxonomy.leaf_ids_for_grade(99) == []


def test_expand_node_ids_and_no_code_slicing():
    assert taxonomy.expand_node_ids([GROUP]) == GROUP_LEAVES
    assert taxonomy.expand_node_ids([LEAF_G5]) == [LEAF_G5]
    assert taxonomy.expand_node_ids([GROUP, LEAF_G6, "A1.2.b"]) == GROUP_LEAVES
    assert taxonomy.expand_node_ids(["A"]) == taxonomy.descendant_leaf_ids("A")
    assert taxonomy.expand_node_ids([]) == []
    with pytest.raises(ValueError, match="Z99"):
        taxonomy.expand_node_ids(["Z99"])
    with pytest.raises(ValueError):
        taxonomy.expand_node_ids([12])  # type: ignore[list-item]
    source = inspect.getsource(taxonomy)
    for forbidden in (".split(", ".rsplit(", "startswith(", "removesuffix("):
        assert forbidden not in source


# --- schema and migration ---------------------------------------------------


def test_fresh_bank_is_v7_without_taxonomy_tables(tmp_path):
    with Database(tmp_path / "bank") as db:
        assert SCHEMA_VERSION == 7
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 7
        tables = {
            row[0] for row in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "units" not in tables and "topics" not in tables
        assert "exercise_topics" in tables
        sql = db.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'exercise_topics'"
        ).fetchone()[0]
        assert "REFERENCES topics" not in sql
        assert "REFERENCES exercises" in sql
        foreign_keys = db.conn.execute("PRAGMA foreign_key_list(exercise_topics)").fetchall()
        assert [row["table"] for row in foreign_keys] == ["exercises"]


def _build_v6_bank(bank: Path) -> None:
    """Create a v7 bank, then restore the v6 taxonomy tables and links."""
    with Database(bank) as db:
        source_id = db.create_source(
            filename="examen.pdf",
            sha256="sha-v6",
            page_count=2,
            format="current",
            original_path="originals/sha-v6.pdf",
            imported_at=NOW,
        )
        exercise_id = db.insert_exercise(
            source_id=source_id,
            subject=1,
            exercise_number=1,
            transcription_latex="1+1",
            created_at=NOW,
            updated_at=NOW,
        )
        db.replace_exercise_images(
            exercise_id,
            [
                {
                    "part": 1,
                    "filename": "images/1/s1-ex-01.png",
                    "page": 1,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 10,
                    "bbox_height": 10,
                }
            ],
        )
        db.create_user("admin", "hash", "admin", NOW)
        db.insert_ai_call(
            at=NOW,
            operation="classify",
            model="model",
            source_id=source_id,
            exercise_id=exercise_id,
            page=None,
            prompt_tokens=10,
            completion_tokens=5,
            cost_usd=0.001,
            status="ok",
            error=None,
        )
        db.conn.executescript(
            """
            DROP TABLE exercise_topics;
            CREATE TABLE units (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                grade INTEGER NOT NULL CHECK (grade BETWEEN 5 AND 8),
                domain TEXT NOT NULL,
                name TEXT NOT NULL,
                UNIQUE (grade, name)
            );
            CREATE TABLE topics (
                id TEXT PRIMARY KEY,
                unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
                grade INTEGER NOT NULL CHECK (grade BETWEEN 5 AND 8),
                name TEXT NOT NULL,
                position INTEGER NOT NULL,
                UNIQUE (unit_id, name)
            );
            CREATE TABLE exercise_topics (
                exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
                topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
                PRIMARY KEY (exercise_id, topic_id)
            );
            INSERT INTO units (id, grade, domain, name) VALUES (1, 6, 'Numere', 'Unit');
            INSERT INTO topics (id, unit_id, grade, name, position)
                VALUES ('X01', 1, 6, 'Tema veche', 1);
            INSERT INTO exercise_topics (exercise_id, topic_id) VALUES (1, 'X01');
            PRAGMA user_version = 6;
            """
        )


def test_v6_bank_migrates_to_v7_preserving_data(tmp_path):
    bank = tmp_path / "bank"
    _build_v6_bank(bank)
    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 7
        tables = {
            row[0] for row in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "units" not in tables and "topics" not in tables
        foreign_keys = db.conn.execute("PRAGMA foreign_key_list(exercise_topics)").fetchall()
        assert [row["table"] for row in foreign_keys] == ["exercises"]
        source = db.get_source(1)
        assert source is not None and source["sha256"] == "sha-v6"
        exercise = db.get_exercise(1)
        assert exercise is not None
        assert exercise["transcription_latex"] == "1+1"
        assert exercise["images"][0]["filename"] == "images/1/s1-ex-01.png"
        # Old T01-T74 links are invalid, so the table is rebuilt empty.
        assert exercise["topic_ids"] == []
        assert db.get_user("admin") is not None
        assert [call["operation"] for call in db.list_ai_calls()] == ["classify"]
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
        db.replace_exercise_topics(1, GROUP_LEAVES[:2])
        assert db.get_exercise(1)["topic_ids"] == sorted(GROUP_LEAVES[:2])


def test_v1_and_newer_schemas_are_still_rejected(tmp_path):
    old_bank = tmp_path / "v1"
    old_bank.mkdir()
    connection = sqlite3.connect(old_bank / "culegere.sqlite3")
    connection.execute("PRAGMA user_version = 1")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedSchema):
        Database(old_bank)
    new_bank = tmp_path / "v8"
    new_bank.mkdir()
    connection = sqlite3.connect(new_bank / "culegere.sqlite3")
    connection.execute("PRAGMA user_version = 8")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedSchema):
        Database(new_bank)


# --- prompt catalog and AI validation ---------------------------------------


def test_catalog_is_grouped_hierarchy_with_203_leaf_lines():
    catalog = ai.build_taxonomy_catalog(taxonomy.nodes())
    lines = catalog.splitlines()
    leaf_lines = [line for line in lines if line.startswith("- ")]
    header_lines = [line for line in lines if line.startswith("#")]
    assert len(leaf_lines) == 203
    assert len(leaf_lines) + len(header_lines) == len(lines)
    parsed_ids = [line[2:].split(" | ", 1)[0] for line in leaf_lines]
    assert len(set(parsed_ids)) == 203
    assert set(parsed_ids) == taxonomy.leaf_ids()
    for line in leaf_lines:
        topic_id, name = line[2:].split(" | ", 1)
        assert name == taxonomy.by_id(topic_id)["name"]
        assert topic_id.count("|") == 0
    assert "# A | Algebră" in lines
    assert "## A1 | Mulțimi, numere reale și calcul numeric" in lines
    assert "#### A1.2.b | C.m.m.d.c. și c.m.m.m.c." in lines
    assert "##### A1.2.b.1 | Calculul c.m.m.d.c. și c.m.m.m.c." in lines
    assert "- A1.2.b.1.1 | Descompunerea în factori primi" in lines
    # Compact: no full hierarchy path repeated on every line.
    assert len(catalog) < 20_000
    assert all(line.count(" | ") <= 1 for line in leaf_lines)
    # Only leaf IDs are taggable, so no header carries a "- " prefix.
    assert not any(line.startswith("- ") for line in header_lines)


def test_classify_and_chat_prompts_use_the_grouped_catalog(tmp_path):
    catalog = ai.build_taxonomy_catalog(core.list_taxonomy(ADMIN, tmp_path / "bank"))
    items = [{"index": 0, "transcription_latex": "Calculați c.m.m.d.c. al numerelor 12 și 18."}]
    prompt = ai.classify_batch_prompt(taxonomy.nodes(), items)
    assert prompt.count(catalog) == 1
    assert '"topic_ids": ["A1.2.b.1.1"]' in prompt
    assert "A1.2.b |" not in prompt.replace(catalog, "")
    assert "T01" not in prompt
    system_prompt = chat.build_system_prompt(
        taxonomy.nodes(), chat.SessionState(), tmp_path / "bank"
    )
    assert catalog in system_prompt
    assert "- A1.2.b.1.1 | Descompunerea în factori primi" in system_prompt


def test_validate_topic_ids_accepts_leaves_only():
    valid = taxonomy.leaf_ids()
    assert ai._validate_topic_ids([LEAF_G6], valid) == [LEAF_G6]
    for bad in ("T01", "T56", GROUP, "A", "A1.2.b.1", "Z99"):
        with pytest.raises(ai.AIValidationError):
            ai._validate_topic_ids([bad], valid)
    with pytest.raises(ai.AIValidationError):
        ai._validate_topic_ids([], valid)


def test_enrichment_rejects_group_ids_from_the_ai(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source_id = db.create_source(
            filename="ex.json",
            sha256="sha",
            page_count=0,
            format="typed",
            original_path="originals/sha.json",
            imported_at=NOW,
        )
        db.insert_exercise(
            source_id=source_id,
            position=1,
            transcription_latex="Calculați.",
            created_at=NOW,
            updated_at=NOW,
        )
    fake = FakeClient([{"results": [{"index": 0, "topic_ids": [GROUP]}]}])
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 0
    assert summary.failed == 1
    assert core.list_exercises(ADMIN, bank)[0]["topic_ids"] == []
    logs = Database(bank).list_ai_calls()
    assert "unknown topic ID" in logs[-1]["error"]


# --- core search roll-up and grade filters ----------------------------------


def _bank_with_exercises(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source_id = db.create_source(
            filename="ex.json",
            sha256="sha",
            page_count=0,
            format="typed",
            original_path="originals/sha.json",
            imported_at=NOW,
        )
        for position, topics_ in enumerate(
            (
                [LEAF_G5],
                [LEAF_G5_OTHER],
                [GROUP_LEAVES[0]],
                [GROUP_LEAVES[1], "A1.2.b.2.1"],
                [LEAF_G8],
            ),
            start=1,
        ):
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                transcription_latex=f"Exercițiul {position}",
                created_at=NOW,
                updated_at=NOW,
            )
            db.replace_exercise_topics(exercise_id, topics_)
    return bank


def test_core_search_and_picker_accept_generic_node_ids(tmp_path):
    bank = _bank_with_exercises(tmp_path)
    by_group = core.search_exercises(ADMIN, bank, topic_id=GROUP)
    assert [exercise["id"] for exercise in by_group] == [3, 4]
    by_leaf = core.search_exercises(ADMIN, bank, topic_id=GROUP_LEAVES[1])
    assert [exercise["id"] for exercise in by_leaf] == [4]
    by_subdomain = core.search_exercises(ADMIN, bank, topic_id="A1.2")
    assert [exercise["id"] for exercise in by_subdomain] == [3, 4]
    by_area = core.search_exercises(ADMIN, bank, topic_id="A")
    assert [exercise["id"] for exercise in by_area] == [1, 2, 3, 4, 5]
    sheet = core.search_sheet_exercises(ADMIN, bank, topic_ids=[GROUP])
    assert [exercise["id"] for exercise in sheet] == [3, 4]
    listed = core.list_exercises_by_topics(ADMIN, bank, [GROUP])
    assert [exercise["id"] for exercise in listed] == [3, 4]
    assert core.list_exercises_by_topics(ADMIN, bank, [GROUP_LEAVES[0], GROUP_LEAVES[1]]) == listed
    assert core.list_exercises_by_topics(ADMIN, bank, ["A"]) == core.search_exercises(
        ADMIN, bank, topic_id="A"
    )


def test_core_search_grade_filters_use_leaf_grades(tmp_path):
    bank = _bank_with_exercises(tmp_path)
    assert [exercise["id"] for exercise in core.search_exercises(ADMIN, bank, grade=5)] == [1, 2]
    assert [exercise["id"] for exercise in core.search_exercises(ADMIN, bank, grade=6)] == [3, 4]
    assert [exercise["id"] for exercise in core.search_exercises(ADMIN, bank, grade=7)] == []
    assert [exercise["id"] for exercise in core.search_exercises(ADMIN, bank, grade=8)] == [5]
    combined = core.search_exercises(ADMIN, bank, topic_id=GROUP, grade=6)
    assert [exercise["id"] for exercise in combined] == [3, 4]
    assert core.search_exercises(ADMIN, bank, topic_id=GROUP, grade=5) == []
    sheet = core.search_sheet_exercises(ADMIN, bank, grade=6)
    assert [exercise["id"] for exercise in sheet] == [3, 4]
    assert core.search_sheet_exercises(ADMIN, bank, topic_ids=[GROUP], grade=8) == []
    with pytest.raises(ValueError):
        core.search_exercises(ADMIN, bank, grade=4)
    with pytest.raises(ValueError):
        core.search_sheet_exercises(ADMIN, bank, grade=9)


def test_search_rejects_unknown_node_ids(tmp_path):
    bank = _bank_with_exercises(tmp_path)
    with pytest.raises(ValueError, match="Z99"):
        core.search_exercises(ADMIN, bank, topic_id="Z99")
    with pytest.raises(ValueError, match="Z99"):
        core.search_sheet_exercises(ADMIN, bank, topic_ids=["Z99"])
    with pytest.raises(ValueError, match="Z99"):
        core.list_exercises_by_topics(ADMIN, bank, ["Z99"])
    with pytest.raises(ValueError):
        core.search_sheet_exercises(ADMIN, bank, topic_ids=[LEAF_G5, 7])


def test_list_taxonomy_returns_file_nodes_and_checks_actor(tmp_path):
    nodes = core.list_taxonomy(ADMIN, tmp_path / "bank")
    assert nodes == taxonomy.nodes()
    assert len(nodes) == 353
    with pytest.raises(TypeError):
        core.list_taxonomy("admin", tmp_path / "bank")


# --- write validation -------------------------------------------------------


def test_save_enrichment_expands_generic_ids_to_leaves(tmp_path):
    bank = _bank_with_exercises(tmp_path)
    saved = core.save_enrichment(ADMIN, bank, 1, "Transcriere", [], [GROUP])
    assert saved["topic_ids"] == sorted(GROUP_LEAVES)
    assert len(saved["topic_ids"]) == 7
    with Database(bank) as db:
        rows = db.conn.execute("SELECT topic_id FROM exercise_topics WHERE exercise_id = 1")
        assert sorted(row[0] for row in rows) == sorted(GROUP_LEAVES)
        assert all(taxonomy.is_leaf(row[0]) for row in rows)
    with pytest.raises(ValueError, match="Z99"):
        core.save_enrichment(ADMIN, bank, 2, "Transcriere", [], ["Z99"])
    assert core.read_exercise(ADMIN, bank, 2)["transcription_latex"] == "Exercițiul 2"
    with pytest.raises(ValueError):
        core.save_enrichment(ADMIN, bank, 2, "Transcriere", [], [])


@needs_sample
def test_import_manual_topic_expands_generic_ids(tmp_path):
    bank = tmp_path / "bank"
    summary = core.import_manual(ADMIN, bank, SAMPLE, "1.1", scale=0.2, topic_ids=[GROUP])
    exercises = core.list_exercises(ADMIN, bank, source_id=summary.source_id)
    assert exercises
    assert all(sorted(exercise["topic_ids"]) == sorted(GROUP_LEAVES) for exercise in exercises)
    fresh = tmp_path / "fresh"
    with pytest.raises(ValueError, match="Z99"):
        core.import_manual(ADMIN, fresh, SAMPLE, "1.1", scale=0.2, topic_ids=["Z99"])
    assert not fresh.exists() or core.list_sources(ADMIN, fresh) == []


def test_generation_accepts_generic_not_unknown(tmp_path):
    bank = _bank_with_exercises(tmp_path)
    fake = FakeClient([{"exercises": [{"text_latex": "Nou", "choices": []}]}])
    result = generation.generate_exercises(ADMIN, bank, topic_ids=[GROUP], count=1, client=fake)
    assert result == [{"text_latex": "Nou", "choices": []}]
    assert "Theme topics: C.m.m.d.c. și c.m.m.m.c." in fake.prompts[0]
    with pytest.raises(ValueError, match="Z99"):
        generation.generate_exercises(
            ADMIN, bank, topic_ids=["Z99"], count=1, client=FakeClient([])
        )


# --- stale IDs and labels ---------------------------------------------------


def test_stale_topic_id_renders_raw_code_and_never_crashes(tmp_path):
    bank = _bank_with_exercises(tmp_path)
    with Database(bank) as db:
        db.replace_exercise_topics(3, ["X01", GROUP_LEAVES[0]])
    exercise = core.read_exercise(ADMIN, bank, 3)
    assert "X01" in exercise["topic_ids"]
    assert core.topic_names(exercise) == ["Descompunerea în factori primi", "X01"]
    assert core.topic_name("X01") == "X01"
    summary = chat._exercise_summary(exercise)
    assert summary["topic_ids"] == exercise["topic_ids"]
    assert summary["topics"] == ["Descompunerea în factori primi", "X01"]
    found = core.search_exercises(ADMIN, bank, topic_id=GROUP_LEAVES[0])
    assert [item["id"] for item in found] == [3]
    assert core.search_exercises(ADMIN, bank, grade=6)[0]["topic_ids"] == [
        GROUP_LEAVES[0],
        "X01",
    ]
    with pytest.raises(ValueError, match="X01"):
        core.search_sheet_exercises(ADMIN, bank, topic_ids=["X01"])

    core.create_admin("admin", "password", bank)
    client = TestClient(create_app(bank))
    response = client.post(
        "/login",
        data={"username": "admin", "password": "password"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    detail = client.get("/sources/1/exercises/3")
    assert detail.status_code == 200
    assert "X01" in detail.text
    assert "Descompunerea în factori primi" in detail.text
    listing = client.get("/sources/1")
    assert listing.status_code == 200
    assert "X01" in listing.text


# --- picker and labels ------------------------------------------------------


def test_picker_groups_hierarchy_and_expands_generic_selection(tmp_path, login):
    bank = _bank_with_exercises(tmp_path)
    core.create_admin("admin", "password", bank)
    client = TestClient(create_app(bank))
    login(client)
    page = client.get("/sheets/personalised")
    assert page.status_code == 200
    text = page.text
    assert "Algebră" in text and "Geometrie" in text
    for node_id in ("A", "A1", "A1.2", GROUP, "A1.2.b.1", LEAF_G6, LEAF_G8):
        assert f'name="topics" value="{node_id}"' in text
    assert "clasa a VI-a" in text
    assert "clasa a V-a" in text
    assert "Descompunerea în factori primi" in text
    assert 'name="grade"' in text

    generic = client.get("/sheets/personalised", params={"topics": GROUP})
    assert generic.status_code == 200
    body = generic.text
    assert body.count('name="exercises"') == 2
    assert 'name="exercises" value="3"' in body
    assert 'name="exercises" value="4"' in body
    assert 'name="exercises" value="1"' not in body
    assert f'value="{GROUP}" checked' in body
    assert "C.m.m.d.c. și c.m.m.m.c." in body
    assert "Descompunerea în factori primi" in body

    parent = client.get("/sheets/personalised", params={"topics": "A1.2"})
    assert parent.text.count('name="exercises"') == 2
    area = client.get("/sheets/personalised", params={"topics": "A"})
    assert area.text.count('name="exercises"') == 5

    grade_only = client.get("/sheets/personalised", params={"grade": "5"})
    assert grade_only.text.count('name="exercises"') == 2
    grade_filtered = client.get("/sheets/personalised", params={"topics": GROUP, "grade": "6"})
    assert grade_filtered.text.count('name="exercises"') == 2
    grade_mismatch = client.get("/sheets/personalised", params={"topics": GROUP, "grade": "5"})
    assert "Niciun exercițiu găsit pentru temele alese." in grade_mismatch.text
    assert client.get("/sheets/personalised", params={"grade": "9"}).status_code == 400
    assert client.get("/sheets/personalised", params={"grade": "x"}).status_code == 400
    assert client.get("/sheets/personalised", params={"topics": "Z99"}).status_code == 400


def test_cli_search_grade_and_generic_topic(tmp_path, capsys):
    bank = _bank_with_exercises(tmp_path)
    assert cli.main(["search", "--bank", str(bank), "--grade", "6"]) == 0
    out = capsys.readouterr().out
    assert out.count("[ex.json]") == 2
    assert "Descompunerea în factori primi" in out
    assert cli.main(["search", "--bank", str(bank), "--topic", GROUP]) == 0
    assert capsys.readouterr().out.count("[ex.json]") == 2
    assert cli.main(["search", "--bank", str(bank), "--topic", "Z99"]) == 1
    assert "Eroare:" in capsys.readouterr().out
    assert cli.main(["search", "--bank", str(bank), "--grade", "7"]) == 0
    assert "Niciun exercițiu găsit." in capsys.readouterr().out


def test_mcp_and_chat_search_schema_keeps_grade_and_leaf_examples():
    for definitions in (chat.tool_definitions(), chat.mcp_tool_definitions()):
        search = next(
            item for item in definitions if item["function"]["name"] == "search_exercises"
        )
        properties = search["function"]["parameters"]["properties"]
        assert properties["grade"] == {"type": "integer", "minimum": 5, "maximum": 8}
        description = properties["topic_ids"]["description"]
        assert "A1.2.b.1.1" in description
        assert "T56" not in description
