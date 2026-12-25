"""Local MP3 cache: one file per distinct clip, named by a hash of what was asked for (D39).

A file that is not MP3 audio counts as missing, so it is made again and replaced (D46).
The same name is used inside the .apkg, so importing a deck again never duplicates media.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from anki_flashcard_maker.audio.client import OUTPUT_FORMAT
from anki_flashcard_maker.audio.mp3 import is_mp3
from anki_flashcard_maker.audio.ssml import AZURE, Clip

DEFAULT_AUDIO_DIR = Path("data/audio")


def file_name(clip: Clip) -> str:
    if clip.service == AZURE:
        parts = [clip.voice, OUTPUT_FORMAT, clip.body]  # as it was before D57: never change this
    else:
        parts = ["service", clip.service, clip.voice, clip.body]
    blob = json.dumps(parts, ensure_ascii=False)
    return f"ankimaker-{hashlib.sha256(blob.encode()).hexdigest()[:24]}.mp3"


class AudioCache:
    def __init__(self, directory: Path = DEFAULT_AUDIO_DIR) -> None:
        self._dir = directory

    def get(self, clip: Clip) -> Path | None:
        path = self._dir / file_name(clip)
        return path if path.is_file() and is_mp3(path.read_bytes()) else None

    def put(self, clip: Clip, audio: bytes) -> Path:
        """Written to a `.part` file first, so an interrupted run leaves no broken MP3."""
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self._dir / file_name(clip)
        part = path.with_name(path.name + ".part")
        part.write_bytes(audio)
        part.replace(path)
        return path
