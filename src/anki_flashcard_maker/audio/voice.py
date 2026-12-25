"""What deck making needs from a voice service, whichever it is (D52, D57).

Deck making asks for a word, with Wiktionary's stressed spelling and IPA, or a sentence. The service
turns that into its own kind of request. To add one, subclass `VoiceService`; nothing in deck
making, the cache or the spending limits has to change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.usage import Service, UsageLedger


class TTSCredentialsError(Exception):
    """The service needs a key that is missing or was rejected."""


class TTSRefused(Exception):
    """The service cannot serve further requests (quota used up, access denied, unreachable):
    stop this run. Clips already made are cached, so running again continues."""


class TTSRateLimited(Exception):
    """Asked to slow down. `retry_after` is in seconds, if the service gave it."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("rate limited (HTTP 429)")
        self.retry_after = retry_after


class TTSVoiceRejected(Exception):
    """The service has no such voice, so no clip in it can be made (D44)."""


class TTSRequestFailed(Exception):
    """This one request gave no audio."""


class VoiceService(ABC):
    """One voice service. The abstract members have no defaults, so each service must state them."""

    # Pacing limit; None means no pacing.
    requests_per_minute: int | None = None

    @property
    @abstractmethod
    def name(self) -> str:
        """Part of every clip's identity, so two services' clips are never mixed up. Change it if
        the same request would sound different, such as for a new version of the voice."""

    @property
    @abstractmethod
    def label(self) -> str:
        """What the user calls it."""

    @property
    @abstractmethod
    def counts_towards(self) -> Service | None:
        """The monthly limit its characters count towards. None only if it can never cost
        anything, such as a voice that runs on this computer."""

    @abstractmethod
    def choose_voice(self, wanted: str | None) -> str:
        """The voice to use, given `--voice` or None. Raises ValueError if it can't be one."""

    @abstractmethod
    def word(self, voice: str, stressed: str, ipa: Sequence[str]) -> tuple[Clip, bool]:
        """The clip for a word, and whether it will have Wiktionary's stress."""

    @abstractmethod
    def sentence(self, voice: str, text: str) -> Clip:
        """The clip for a sentence, which has no stress marks."""

    @abstractmethod
    def request(self, clip: Clip) -> str:
        """What is sent for a clip."""

    @abstractmethod
    def _check(self, voice: str) -> None:
        """Raise one of the errors above if the service isn't working or lacks the voice.
        Must cost nothing."""

    @abstractmethod
    def _send(self, request: str) -> bytes:
        """Send one request and return the MP3. Must not try again by itself: a second request
        would not be counted."""

    def billable(self, request: str) -> int:
        """The most characters the service could charge for."""
        return len(request)

    def left_this_month(self) -> int | None:
        """The characters left of the monthly limit; None if nothing is counted."""
        if self.counts_towards is None:
            return None
        return UsageLedger().left(self.counts_towards)

    def check(self, voice: str) -> None:
        """Whether sound can be made now. Asked before the AI is paid (D51)."""
        if self.counts_towards is not None:
            UsageLedger().require(self.counts_towards, 1)
        self._check(voice)

    def synthesize(self, request: str) -> bytes:
        """The MP3 for one request. Counted before sending and never taken back: whether a failed
        request was charged can't be known (D55)."""
        if self.counts_towards is not None:
            UsageLedger().reserve(self.counts_towards, self.billable(request))
        return self._send(request)
