"""A stand-in for Azure Speech. Tests never call the real service."""

from __future__ import annotations

from dataclasses import dataclass, field

# One frame as Azure sends them (MPEG-2 layer III, 24 kHz, 48 kbit/s, mono): 144 bytes, 24 ms.
# With no audio data in it, it decodes to silence.
FRAME = b"\xff\xf3\x64\xc4" + bytes(140)


def _synchsafe(n: int) -> bytes:
    return bytes((n >> shift) & 0x7F for shift in (21, 14, 7, 0))


def silent_mp3(text: str = "", seconds: float = 0.1) -> bytes:
    """A playable, silent MP3 that carries `text` in an ID3 tag, so tests can tell clips apart."""
    content = b"\x03ssml\x00" + text.encode()  # 3 = UTF-8
    frame = b"TXXX" + _synchsafe(len(content)) + b"\x00\x00" + content
    tag = b"ID3\x04\x00\x00" + _synchsafe(len(frame)) + frame
    return tag + FRAME * max(2, round(seconds / 0.024))


@dataclass
class FakeTTS:
    """Returns a silent MP3 holding the SSML. `errors` are raised first, in order."""

    errors: list[Exception] = field(default_factory=list)
    requests_per_minute: int | None = None
    calls: list[str] = field(default_factory=list)
    seconds: float = 0.1

    def synthesize(self, ssml: str) -> bytes:
        self.calls.append(ssml)
        if self.errors:
            raise self.errors.pop(0)
        return silent_mp3(ssml, self.seconds)
