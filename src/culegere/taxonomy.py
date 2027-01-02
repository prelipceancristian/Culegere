"""File-first taxonomy loaded from ``specs/taxonomy-v2.json``.

The JSON is the single source of truth: no taxonomy tables, no seeding. Every
derived value (``level``, ``position``, ``is_leaf``, descendant leaves and
grade roll-ups) is computed by walking the JSON tree; dot codes are opaque IDs
and are never string-parsed for hierarchy logic.

Levels: 1 area, 2 domain, 3 subdomain, 4 micro-topic, 5 sub-item, 6 detail.
A leaf (no children) is a sub-item without ``details`` or a detail; it carries
its taught ``grade`` (5-8). Non-leaf nodes carry the ``grades`` (min, max) of
their descendant leaves. ``position`` is the 0-based index among the siblings
in the JSON document.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "specs" / "taxonomy-v2.json"

LEVEL_AREA = 1
LEVEL_DOMAIN = 2
LEVEL_SUBDOMAIN = 3
LEVEL_MICRO_TOPIC = 4
LEVEL_SUB_ITEM = 5
LEVEL_DETAIL = 6

# JSON key holding the children of a node at a given level.
_CHILD_KEYS = {
    LEVEL_AREA: "domains",
    LEVEL_DOMAIN: "subdomains",
    LEVEL_SUBDOMAIN: "micro_topics",
    LEVEL_MICRO_TOPIC: "sub_items",
    LEVEL_SUB_ITEM: "details",
}


@dataclass(frozen=True)
class _Taxonomy:
    nodes: tuple[dict, ...]
    by_id: dict[str, dict]
    children: dict[str, tuple[str, ...]]
    leaf_ids: tuple[str, ...]
    descendants: dict[str, tuple[str, ...]]


def _flatten(raw: dict) -> tuple[list[dict], dict[str, list[str]]]:
    """Flatten the JSON tree in document order, deriving every node field."""
    nodes: list[dict] = []
    child_ids: dict[str, list[str]] = {}

    def walk(item: dict, parent_id: str | None, level: int, position: int) -> None:
        child_key = _CHILD_KEYS.get(level)
        raw_children = item.get(child_key, []) if child_key is not None else []
        node_id = item["id"]
        node = {
            "id": node_id,
            "name": item["name"],
            "parent_id": parent_id,
            "level": level,
            "position": position,
            "is_leaf": not raw_children,
            "grade": item.get("grade") if not raw_children else None,
            "grades": None,
        }
        nodes.append(node)
        ids = child_ids.setdefault(node_id, [])
        for child_position, child in enumerate(raw_children):
            ids.append(child["id"])
            walk(child, node_id, level + 1, child_position)

    for position, area in enumerate(raw.get("areas", [])):
        walk(area, None, LEVEL_AREA, position)
    return nodes, child_ids


def _build(raw: dict) -> _Taxonomy:
    nodes, child_ids = _flatten(raw)
    by_id: dict[str, dict] = {}
    for node in nodes:
        if node["id"] in by_id:
            raise ValueError(f"taxonomy contains duplicate node ID: {node['id']}")
        by_id[node["id"]] = node

    # Bottom-up: children always come after their parent in document order.
    descendants: dict[str, tuple[str, ...]] = {}
    for node in reversed(nodes):
        node_id = node["id"]
        ids = child_ids.get(node_id, [])
        if not ids:
            grade = node["grade"]
            if isinstance(grade, bool) or not isinstance(grade, int) or not 5 <= grade <= 8:
                raise ValueError(f"taxonomy leaf {node_id} needs an integer grade 5-8")
            descendants[node_id] = (node_id,)
            continue
        leaves: list[str] = []
        for child_id in ids:
            leaves.extend(descendants[child_id])
        descendants[node_id] = tuple(leaves)
        grades = [by_id[leaf_id]["grade"] for leaf_id in leaves]
        node["grades"] = (min(grades), max(grades))

    leaf_ids = tuple(node["id"] for node in nodes if node["is_leaf"])
    return _Taxonomy(
        nodes=tuple(nodes),
        by_id=by_id,
        children={node_id: tuple(ids) for node_id, ids in child_ids.items()},
        leaf_ids=leaf_ids,
        descendants=descendants,
    )


@cache
def _load(path_str: str) -> _Taxonomy:
    path = Path(path_str)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("areas"), list):
        raise ValueError(f"invalid taxonomy file: {path}")
    return _build(data)


def _current() -> _Taxonomy:
    return _load(str(TAXONOMY_PATH))


def nodes() -> list[dict]:
    """Every node in document order (areas first, then their descendants)."""
    return [dict(node) for node in _current().nodes]


def by_id(node_id: str) -> dict | None:
    """Return the node with this ID as an opaque key, or None."""
    node = _current().by_id.get(node_id)
    return dict(node) if node is not None else None


def children(node_id: str) -> list[dict]:
    """Direct child nodes in sibling order; empty for leaves and unknown IDs."""
    current = _current()
    return [dict(current.by_id[child_id]) for child_id in current.children.get(node_id, ())]


def leaves() -> list[dict]:
    """Every leaf node in document order."""
    current = _current()
    return [dict(current.by_id[node_id]) for node_id in current.leaf_ids]


def leaf_ids() -> set[str]:
    """The set of valid leaf topic IDs (the only IDs exercises may be tagged with)."""
    return set(_current().leaf_ids)


def is_node(node_id: str) -> bool:
    return node_id in _current().by_id


def is_leaf(node_id: str) -> bool:
    node = _current().by_id.get(node_id)
    return bool(node is not None and node["is_leaf"])


def descendant_leaf_ids(node_id: str) -> list[str]:
    """Leaves under a node in document order; a leaf returns itself, unknown returns []."""
    return list(_current().descendants.get(node_id, ()))


def leaf_grade(node_id: str) -> int | None:
    """The taught grade of a leaf; None for generic and unknown nodes."""
    node = _current().by_id.get(node_id)
    if node is None or not node["is_leaf"]:
        return None
    return node["grade"]


def grade_range(node_id: str) -> tuple[int, int] | None:
    """The (min, max) grade range of a node's descendant leaves; None if unknown."""
    node = _current().by_id.get(node_id)
    if node is None:
        return None
    if node["is_leaf"]:
        return (node["grade"], node["grade"])
    return node["grades"]


def leaf_ids_for_grade(grade: int) -> list[str]:
    """Leaf IDs taught in the given grade, in document order."""
    current = _current()
    return [node_id for node_id in current.leaf_ids if current.by_id[node_id]["grade"] == grade]


def display_name(node_id: str) -> str:
    """The node name, or the raw code for a stale/unknown ID (never raises)."""
    node = _current().by_id.get(node_id)
    return node["name"] if node is not None else node_id


def expand_node_ids(node_ids: list[str]) -> list[str]:
    """Validate node IDs and expand them to deduplicated descendant leaf IDs.

    Write/validation path: an unknown or non-string ID raises ``ValueError``.
    Order is preserved (first occurrence wins).
    """
    current = _current()
    expanded: list[str] = []
    for node_id in node_ids:
        if not isinstance(node_id, str):
            raise ValueError("topic ID must be a string")
        if node_id not in current.by_id:
            raise ValueError(f"unknown topic ID: {node_id}")
        for leaf_id in current.descendants[node_id]:
            if leaf_id not in expanded:
                expanded.append(leaf_id)
    return expanded
