"""Rebuild the fixtures in tests/fixtures/ from the real dump (docs/decisions.md D8).

Usage: python scripts/make_fixture.py [DUMP] [OUT_DIR]
Copies, unmodified and in dump order, every Russian line for the test words.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

FIXTURES = {
    "kaikki_sample.jsonl": (
        "стать сталь стали делать сделать идти пойти использовать замок знать пять ёж"
        " находить найти ходить на-"
    ),
    # Verbs whose sound has no usable IPA: отжать and отжимать have a phone Azure lacks, and
    # перетасовать, the partner of тасовать, has no entry of its own.
    "kaikki_no_ipa.jsonl": "отжать отжимать тасовать",
}


def main() -> None:
    default_dump = "data/raw/kaikki.org-dictionary-Russian.jsonl"
    dump = Path(sys.argv[1] if len(sys.argv) > 1 else default_dump)
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "tests/fixtures")
    lines: dict[str, list[str]] = {name: [] for name in FIXTURES}
    with dump.open(encoding="utf-8") as src:
        for line in src:
            entry = json.loads(line)
            if entry.get("lang_code") != "ru":
                continue
            for name, words in FIXTURES.items():
                if entry.get("word") in words.split():
                    lines[name].append(line if line.endswith("\n") else line + "\n")
    for name, kept in lines.items():
        (out_dir / name).write_text("".join(kept), encoding="utf-8")
        print(f"wrote {len(kept)} lines to {out_dir / name}")


if __name__ == "__main__":
    main()
