"""Saving never damages an existing deck, and a folder that can't be written to is noticed before
anything is paid for (D58)."""

from __future__ import annotations

import os
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fake_tts import FakeTTS
from fake_world import OLD_DECK, World

from anki_flashcard_maker.cli import main


def _break(monkeypatch: pytest.MonkeyPatch, error: BaseException, at: int) -> None:
    """The `at`th file added to the deck fails."""
    real, count = zipfile.ZipFile.write, 0

    def write(self: zipfile.ZipFile, *args: Any, **kwargs: Any) -> None:
        nonlocal count
        count += 1
        if count == at:
            raise error
        real(self, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "write", write)


@pytest.mark.parametrize("at", [1, 3])
def test_a_failed_save_leaves_the_old_deck(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], at: int
) -> None:
    before = set(world.out.parent.iterdir())
    with monkeypatch.context() as patch:
        _break(patch, OSError(28, "No space left on device"), at)
        assert world.deck() == 1
    assert world.out.read_bytes() == OLD_DECK
    err = capsys.readouterr().err
    assert "error:" in err and "No space left on device" in err and "left alone" in err
    assert {p.suffix for p in set(world.out.parent.iterdir()) - before} <= {".sqlite", ".txt", ""}
    world.log.clear()
    assert world.deck() == 0
    assert world.log == []  # nothing is paid for again


def test_stopping_during_a_save_leaves_the_old_deck(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _break(monkeypatch, KeyboardInterrupt(), 3)
    with pytest.raises(KeyboardInterrupt):
        world.deck()
    assert world.out.read_bytes() == OLD_DECK
    assert not [p for p in world.out.parent.iterdir() if "part" in p.name]


def test_the_old_deck_is_there_until_the_new_one_is_complete(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, seen = os.replace, []

    def replace(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(dst) == world.out:
            seen.append(world.out.read_bytes())
            assert Path(src).parent == world.out.parent  # or it could be half copied
            with zipfile.ZipFile(src) as z:
                assert z.testzip() is None and len(z.namelist()) > 2
        real(src, dst, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    assert world.deck() == 0
    assert seen == [OLD_DECK]
    assert world.files_in_deck() > 0


def test_a_link_to_the_deck_stays_a_link(world: World, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    target = tmp_path / "elsewhere" / "deck.apkg"
    world.out.rename(target)
    world.out.symlink_to(target)
    assert world.deck() == 0
    assert world.out.is_symlink() and zipfile.is_zipfile(target)


# Folders


def _read_only(folder: Path) -> None:
    folder.mkdir(exist_ok=True)
    folder.chmod(0o500)


def _out(world: World, tmp_path: Path) -> Path:
    world.out = tmp_path / "locked" / "out.apkg"
    return tmp_path / "locked"


def _audio(world: World, tmp_path: Path) -> Path:
    world.audio = tmp_path / "locked"
    return tmp_path / "locked"


def _audio_to_be_made(world: World, tmp_path: Path) -> Path:
    world.audio = tmp_path / "locked" / "new" / "audio"
    return tmp_path / "locked"


def _ai(world: World, tmp_path: Path) -> Path:
    world.ai_cache = tmp_path / "locked" / "ai.sqlite"
    return tmp_path / "locked"


@pytest.mark.parametrize("which", [_out, _audio, _audio_to_be_made, _ai])
def test_a_folder_that_cannot_be_written_to_stops_it_first(
    world: World,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    which: Callable[[World, Path], Path],
) -> None:
    locked = which(world, tmp_path)
    _read_only(locked)
    try:
        assert world.deck() == 1
    finally:
        locked.chmod(0o700)
    assert world.log == []
    err = capsys.readouterr().err
    assert "error:" in err and str(locked) in err and "Nothing was sent" in err
    assert "Traceback" not in err
    assert list(locked.iterdir()) == []
    assert world.deck() == 0


def test_a_missing_deck_folder_stops_it_first(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world.out = tmp_path / "typo" / "out.apkg"
    assert world.deck() == 1
    assert world.log == []
    err = capsys.readouterr().err
    assert str(tmp_path / "typo") in err and "doesn't exist" in err


def test_a_folder_in_place_of_the_deck_stops_it_first(world: World, tmp_path: Path) -> None:
    world.out = tmp_path / "folder"
    world.out.mkdir()
    assert world.deck() == 1
    assert world.log == []


def test_a_read_only_sentence_cache_stops_it_first(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its folder is fine, but the sentences paid for could not be kept."""
    assert world.deck("--no-audio", text="Мы делаем.") == 0
    world.log.clear()
    world.ai_cache.chmod(0o400)
    assert world.deck() == 1
    assert world.log == []
    assert str(world.ai_cache) in capsys.readouterr().err


def test_only_the_folders_it_needs(world: World, tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    _read_only(locked)
    world.audio, world.ai_cache = locked / "audio", locked / "ai.sqlite"
    try:
        assert world.deck("--no-ai", "--no-audio") == 0
        assert world.deck("--dry-run") == 0
    finally:
        locked.chmod(0o700)


@pytest.mark.parametrize("which", ["out", "cache"])
def test_audio_samples_check_their_folders_too(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str], which: str
) -> None:
    locked = tmp_path / "locked"
    _read_only(locked)
    folders = {"out": tmp_path / "out", "cache": tmp_path / "cache"} | {which: locked / "x"}
    args = ["audio-sample", "замок", "--db", str(db_path), "--out", str(folders["out"])]
    tts = FakeTTS()
    try:
        assert main([*args, "--audio-cache", str(folders["cache"])], tts_backend=tts) == 1
    finally:
        locked.chmod(0o700)
    assert tts.calls == []
    assert str(locked) in capsys.readouterr().err
