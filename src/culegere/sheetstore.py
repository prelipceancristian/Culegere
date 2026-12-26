"""Durable on-disk store for MCP sheet snapshots.

The MCP server is a separate process from the web app, so MCP sheets are stored
as standalone JSON snapshots under the shared bank directory. The web app reads
them through the same bank path and serves them at ``/sheets/mcp/{sheet_id}``.
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import time
from pathlib import Path

_SHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class SheetStore:
    """Persist standalone sheet snapshots as JSON files under the bank."""

    def __init__(
        self,
        bank_dir: Path,
        base_url: str = "",
        max_sheet_age_days: int | None = 30,
    ) -> None:
        self.bank_dir = Path(bank_dir)
        self.base_url = base_url
        self.max_sheet_age_days = max_sheet_age_days

    @property
    def store_dir(self) -> Path:
        return self.bank_dir / "mcp_sheets"

    def sheet_path(self, sheet_id: str) -> Path:
        return self.store_dir / f"{sheet_id}.json"

    def save(self, sheet_id: str, entries: list[dict]) -> None:
        if not _SHEET_ID_RE.match(sheet_id):
            raise ValueError(f"invalid sheet id: {sheet_id!r}")
        self._prune()
        self.store_dir.mkdir(parents=True, exist_ok=True)
        target = self.sheet_path(sheet_id)
        temp = self.store_dir / f".{sheet_id}.{secrets.token_hex(6)}.tmp"
        data = json.dumps(copy.deepcopy(entries), ensure_ascii=False)
        try:
            temp.write_text(data, encoding="utf-8")
            os.replace(temp, target)
        finally:
            if temp.exists():
                temp.unlink()

    def load(self, sheet_id: str) -> list[dict] | None:
        if not _SHEET_ID_RE.match(sheet_id):
            return None
        path = self.sheet_path(sheet_id)
        try:
            raw = path.read_text(encoding="utf-8")
            entries = json.loads(raw)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            return None
        return entries

    def url(self, sheet_id: str) -> str:
        return f"{self.base_url.rstrip('/')}/sheets/mcp/{sheet_id}"

    def _prune(self) -> None:
        if not self.max_sheet_age_days or self.max_sheet_age_days <= 0:
            return
        if not self.store_dir.is_dir():
            return
        cutoff = time.time() - self.max_sheet_age_days * 86400
        for path in self.store_dir.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue
