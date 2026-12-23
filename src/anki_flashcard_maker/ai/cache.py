"""Local cache of AI results, one row per item (docs/decisions.md D34).

A result is keyed on the task, its prompt version, the model and the item itself, so the
same question is never paid for twice, and changing the prompt or model asks again.
Only results that passed validation are stored.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from types import TracebackType
from typing import Any

DEFAULT_CACHE_PATH = Path("data/ai_cache.sqlite")

JSON = dict[str, Any]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_result (
    key TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    model TEXT NOT NULL,
    created REAL NOT NULL,
    result_json TEXT NOT NULL
)
"""


def cache_key(task: str, prompt_version: int, model: str, item: JSON) -> str:
    blob = json.dumps(
        {"task": task, "prompt_version": prompt_version, "model": model, "item": item},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


class AICache:
    """SQLite-backed cache. `readonly` (for --dry-run) never creates or writes the file."""

    def __init__(self, path: Path, *, readonly: bool = False) -> None:
        self._readonly = readonly
        self._con: sqlite3.Connection | None
        if readonly:
            self._con = (
                sqlite3.connect(f"file:{path}?mode=ro", uri=True) if path.is_file() else None
            )
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._con = sqlite3.connect(path)
            self._con.execute(_SCHEMA)
            self._con.commit()

    def get(self, key: str) -> JSON | None:
        if self._con is None:
            return None
        try:
            row = self._con.execute(
                "SELECT result_json FROM ai_result WHERE key = ?", (key,)
            ).fetchone()
        except sqlite3.OperationalError:  # read-only file without the table yet
            return None
        if row is None:
            return None
        result: JSON = json.loads(row[0])
        return result

    def put(self, key: str, task: str, model: str, result: JSON) -> None:
        if self._readonly or self._con is None:
            return
        self._con.execute(
            "INSERT OR REPLACE INTO ai_result VALUES (?, ?, ?, ?, ?)",
            (key, task, model, time.time(), json.dumps(result, ensure_ascii=False)),
        )
        self._con.commit()

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    def __enter__(self) -> AICache:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
