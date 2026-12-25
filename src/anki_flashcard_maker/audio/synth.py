"""Turn clips into cached MP3s within a character cap and the service's rate limit (D39)."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from anki_flashcard_maker.audio.cache import AudioCache
from anki_flashcard_maker.audio.mp3 import is_mp3
from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.audio.voice import (
    TTSCredentialsError,
    TTSRateLimited,
    TTSRefused,
    TTSRequestFailed,
    TTSVoiceRejected,
    VoiceService,
)
from anki_flashcard_maker.usage import MonthlyLimitReached

MAX_RETRIES = 2
WINDOW_SECONDS = 60.0
# The longest wait before trying again, whatever Retry-After says: two of F0's windows (D47).
MAX_RETRY_AFTER_SECONDS = 120.0
DEFAULT_MAX_TTS_CHARS = 50_000

Progress = Callable[[int, int], None]
# Called before a rate-limit wait: the seconds, and what the service asked for, if it said.
OnWait = Callable[[float, float | None], None]


@dataclass(slots=True)
class CharBudget:
    """The hard cap on characters sent in one run (`--max-tts-chars`), retries included."""

    max_chars: int
    used: int = 0

    def take(self, chars: int) -> bool:
        if self.used + chars > self.max_chars:
            return False
        self.used += chars
        return True


class Pacer:
    """Allows at most `limit` requests in any 60 seconds; None means no limit."""

    def __init__(
        self,
        limit: int | None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._limit = limit
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque()

    def wait(self) -> None:
        if self._limit is None:
            return
        if len(self._sent) >= self._limit:
            ready = self._sent.popleft() + WINDOW_SECONDS
            self.pause(ready - self._clock())
        self._sent.append(self._clock())

    def pause(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)


@dataclass(slots=True)
class SynthOutcome:
    files: dict[Clip, Path] = field(default_factory=dict)
    hits: int = 0
    requests: int = 0
    capped: list[Clip] = field(default_factory=list)
    failed: dict[Clip, str] = field(default_factory=dict)
    # Voices the service does not have; their clips are in `failed`.
    rejected_voices: set[str] = field(default_factory=set)
    # Why the run stopped sending requests early, if it did.
    stopped: str | None = None
    # What stopped it, if that was the monthly limit or the key.
    error: MonthlyLimitReached | TTSCredentialsError | None = None


def missing_clips(clips: Iterable[Clip], cache: AudioCache) -> list[Clip]:
    """Distinct clips that are not cached, in order."""
    return [c for c in dict.fromkeys(clips) if cache.get(c) is None]


def minimum_seconds(requests: int, per_minute: int | None) -> int:
    """The pacing time alone for this many requests."""
    if per_minute is None:
        return 0
    return max(0, (requests - 1) // per_minute) * int(WINDOW_SECONDS)


def synthesize(
    clips: Iterable[Clip],
    service: VoiceService,
    cache: AudioCache,
    budget: CharBudget,
    *,
    pacer: Pacer | None = None,
    progress: Progress | None = None,
    on_wait: OnWait | None = None,
    unavailable: str | None = None,
) -> SynthOutcome:
    """Cached clips cost nothing; the rest are requested one by one. If the service is already
    known to be `unavailable`, and why, nothing is requested."""
    outcome = SynthOutcome(stopped=unavailable)
    pacer = pacer or Pacer(service.requests_per_minute)
    missing: list[Clip] = []
    for clip in dict.fromkeys(clips):
        if clip.service != service.name:
            raise ValueError(f"a clip for {clip.service} was given to {service.name}")
        path = cache.get(clip)
        if path is None:
            missing.append(clip)
        else:
            outcome.files[clip] = path
            outcome.hits += 1
    for n, clip in enumerate(missing, start=1):
        if outcome.stopped is not None:
            outcome.failed[clip] = outcome.stopped
            continue
        if clip.voice in outcome.rejected_voices:
            outcome.failed[clip] = f"{service.label} has no voice named {clip.voice}"
            continue
        _request(clip, service, cache, budget, pacer, outcome, on_wait)
        if progress is not None:
            progress(n, len(missing))
    return outcome


def _request(
    clip: Clip,
    service: VoiceService,
    cache: AudioCache,
    budget: CharBudget,
    pacer: Pacer,
    outcome: SynthOutcome,
    on_wait: OnWait | None,
) -> None:
    for attempt in range(MAX_RETRIES + 1):
        if not budget.take(clip.chars):
            outcome.capped.append(clip)
            return
        pacer.wait()
        outcome.requests += 1
        try:
            audio = service.synthesize(service.request(clip))
        except TTSRateLimited as err:
            if attempt == MAX_RETRIES:
                outcome.stopped = f"still {err} after {MAX_RETRIES} retries"
                outcome.failed[clip] = outcome.stopped
                return
            asked = err.retry_after
            seconds = min(WINDOW_SECONDS if asked is None else asked, MAX_RETRY_AFTER_SECONDS)
            if on_wait is not None:
                on_wait(seconds, asked)
            pacer.pause(seconds)
        except TTSVoiceRejected as err:
            outcome.rejected_voices.add(clip.voice)
            outcome.failed[clip] = str(err)
            return
        except (MonthlyLimitReached, TTSCredentialsError) as err:
            outcome.stopped, outcome.error = str(err), err
            outcome.failed[clip] = outcome.stopped
            return
        except TTSRefused as err:
            outcome.stopped = str(err)
            outcome.failed[clip] = outcome.stopped
            return
        except TTSRequestFailed as err:
            outcome.failed[clip] = str(err)
            return
        else:
            if not is_mp3(audio):
                outcome.failed[clip] = "the reply was not MP3 audio"
                return
            outcome.files[clip] = cache.put(clip, audio)
            return
