from __future__ import annotations

from pathlib import Path

from anki_flashcard_maker.wiktionary.download import download_dump


def test_download_writes_file_and_leaves_no_part_file(tmp_path: Path) -> None:
    source = tmp_path / "source.jsonl"
    source.write_text('{"word": "замок"}\n', encoding="utf-8")
    dest = tmp_path / "raw" / "dump.jsonl"

    result = download_dump(dest, url=source.as_uri())

    assert result == dest
    assert dest.read_text(encoding="utf-8") == '{"word": "замок"}\n'
    assert not dest.with_name("dump.jsonl.part").exists()
