"""Download the kaikki.org English-Wiktionary Russian dump."""

from __future__ import annotations

import shutil
import urllib.request
from pathlib import Path

DUMP_URL = "https://kaikki.org/dictionary/Russian/kaikki.org-dictionary-Russian.jsonl"
DEFAULT_DUMP_PATH = Path("data/raw/kaikki.org-dictionary-Russian.jsonl")


def download_dump(dest: Path = DEFAULT_DUMP_PATH, url: str = DUMP_URL) -> Path:
    """Stream `url` to `dest`. Writes to a `.part` file first so an interrupted
    download never leaves a truncated dump under the final name."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(url, timeout=60) as response, part.open("wb") as out:
        shutil.copyfileobj(response, out)
    part.replace(dest)
    return dest
