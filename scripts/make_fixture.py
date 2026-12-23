"""Rebuild tests/fixtures/kaikki_sample.jsonl from the real dump (docs/decisions.md D8).

Usage: python scripts/make_fixture.py [DUMP] [OUT]
Copies, unmodified and in dump order, every Russian line for the test words.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

WORDS = frozenset(
    (
        "стать сталь стали делать сделать идти пойти использовать замок знать пять ёж"
        " находить найти ходить на-"
    ).split()
)


def main() -> None:
    default_dump = "data/raw/kaikki.org-dictionary-Russian.jsonl"
    dump = Path(sys.argv[1] if len(sys.argv) > 1 else default_dump)
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "tests/fixtures/kaikki_sample.jsonl")
    kept = 0
    with dump.open(encoding="utf-8") as src, out.open("w", encoding="utf-8") as dst:
        for line in src:
            entry = json.loads(line)
            if entry.get("lang_code") == "ru" and entry.get("word") in WORDS:
                dst.write(line if line.endswith("\n") else line + "\n")
                kept += 1
    print(f"wrote {kept} lines to {out}")


if __name__ == "__main__":
    main()
