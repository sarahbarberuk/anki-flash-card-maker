"""Stand-ins for voice services. Tests never call a real one."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from anki_flashcard_maker.audio.client import AzureBackend
from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.audio.voice import VoiceService
from anki_flashcard_maker.usage import Service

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
class FakeTTS(AzureBackend):
    """Azure without the network, key or limits. Returns a silent MP3 holding the SSML. `errors`
    are raised first, in order."""

    errors: list[Exception] = field(default_factory=list)
    requests_per_minute: int | None = None
    calls: list[str] = field(default_factory=list)
    seconds: float = 0.1

    def check(self, voice: str) -> None:
        pass

    def synthesize(self, ssml: str) -> bytes:
        self.calls.append(ssml)
        if self.errors:
            raise self.errors.pop(0)
        return silent_mp3(ssml, self.seconds)


@dataclass
class OtherVoice(VoiceService):
    """A made-up second service that works nothing like Azure: free, unpaced, no SSML or IPA, and
    stress shown by a + before the vowel."""

    name: str = "other-v1"
    label: str = "Other"
    counts_towards: Service | None = None
    errors: list[Exception] = field(default_factory=list)
    check_error: Exception | None = None
    checks: int = 0
    sent: list[str] = field(default_factory=list)

    def choose_voice(self, wanted: str | None) -> str:
        return wanted or "anna"

    def word(self, voice: str, stressed: str, ipa: Sequence[str]) -> tuple[Clip, bool]:
        at = stressed.find("\u0301")
        body = (
            f"{stressed[: at - 1]}+{stressed[at - 1]}{stressed[at + 1 :]}" if at > 0 else stressed
        )
        return Clip(voice, body, self.name), at > 0

    def sentence(self, voice: str, text: str) -> Clip:
        return Clip(voice, text, self.name)

    def request(self, clip: Clip) -> str:
        return f"{clip.voice}|{clip.body}"

    def _check(self, voice: str) -> None:
        self.checks += 1
        if self.check_error:
            raise self.check_error

    def _send(self, request: str) -> bytes:
        self.sent.append(request)
        if self.errors:
            raise self.errors.pop(0)
        return silent_mp3(f"{self.name}|{request}")
