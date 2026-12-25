"""Making one deck, from text to a saved .apkg. The command line and the web page both use this, so
the same rules hold for both: what is checked before anything is paid for, and when there is no deck
(D51, D57, D58).

A `Watcher` is told how it is going and can stop it. The errors here are worded for the command
line; the page has its own words for each kind (`web/messages.py`)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel

from anki_flashcard_maker.ai.batch import CallBudget
from anki_flashcard_maker.ai.cache import DEFAULT_CACHE_PATH, AICache
from anki_flashcard_maker.ai.client import AIBackend
from anki_flashcard_maker.ai.deck import AIReport, FilterFlags, make_notes_with_ai
from anki_flashcard_maker.ai.prompts import RESOLVE_SYSTEM
from anki_flashcard_maker.apkg import write_apkg
from anki_flashcard_maker.audio.cache import DEFAULT_AUDIO_DIR, AudioCache
from anki_flashcard_maker.audio.deck import attach_audio, plan_audio
from anki_flashcard_maker.audio.synth import (
    DEFAULT_MAX_TTS_CHARS,
    CharBudget,
    Pacer,
    SynthOutcome,
    missing_clips,
    synthesize,
)
from anki_flashcard_maker.audio.voice import (
    TTSCredentialsError,
    TTSRateLimited,
    TTSRefused,
    TTSRequestFailed,
    TTSVoiceRejected,
    VoiceService,
)
from anki_flashcard_maker.folders import require_deck, require_file, require_folder
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import NoteData, build_notes
from anki_flashcard_maker.pipeline import extract_lemmas
from anki_flashcard_maker.resolution import resolve_occurrences
from anki_flashcard_maker.usage import MonthlyLimitReached
from anki_flashcard_maker.wiktionary.lookup import DEFAULT_DB_PATH, WiktionaryDB

DEFAULT_MAX_API_CALLS = 10

T = TypeVar("T", bound=BaseModel)

Stage = Literal["words", "sentences", "sound", "saving"]
# off: the service isn't working. limit: this month's. cap: this deck's. voice: there is no such
# voice, which going without the missing sound doesn't help. missing: only some clips failed.
NoAudioKind = Literal["off", "limit", "cap", "voice", "missing"]


@dataclass(frozen=True, slots=True)
class DeckOptions:
    out: Path
    deck_name: str = "Russian"
    db: Path = DEFAULT_DB_PATH
    ai_cache: Path = DEFAULT_CACHE_PATH
    audio_cache: Path = DEFAULT_AUDIO_DIR
    flags: FilterFlags = field(default_factory=FilterFlags)
    no_ai: bool = False
    allow_missing_sound: bool = False
    autoplay: bool = False


class DeckCancelled(Exception):
    """The user stopped it. What was finished is cached."""


class NoNotesError(Exception):
    """There is nothing to put in the deck."""

    def __init__(self, message: str, left_out: Sequence[tuple[str, str]] = ()) -> None:
        super().__init__(message)
        self.left_out = list(left_out)


class SaveError(Exception):
    """The deck couldn't be saved. A deck already there is unchanged."""


class Watcher:
    """Told how a deck is going. This one ignores it all."""

    def notice(self, text: str) -> None:
        """A line for whoever runs the program."""

    def stage(self, stage: Stage) -> None:
        """What is being done now."""

    def clip_done(self, done: int, total: int) -> None:
        """How many of the clips that weren't cached have been dealt with."""

    def waiting(self, seconds: float, asked: float | None) -> None:
        """The voice service asked for a break, of `asked` seconds if it said."""

    def before_request(self) -> None:
        """Called before every request, and before saving. Raise DeckCancelled to stop."""

    def pause(self, seconds: float) -> None:
        """Wait. Raise DeckCancelled to stop."""
        time.sleep(seconds)


@dataclass(slots=True)
class DeckResult:
    notes: list[NoteData]
    # Words with no Wiktionary entry.
    skipped: list[str]
    report: AIReport | None = None
    media: list[Path] = field(default_factory=list)
    # Notes with some sound missing, which was allowed.
    incomplete: list[str] = field(default_factory=list)
    unverified_stress: list[str] = field(default_factory=list)
    outcome: SynthOutcome | None = None


def listed(left_out: Sequence[tuple[str, str]]) -> str:
    return ", ".join(f"{lemma} ({reason})" for lemma, reason in left_out)


_NO_AI_WARNING = (
    "importing this deck removes existing sentences and their sound from those notes if they are "
    "already in Anki."
)
WITHOUT_SENTENCES = (
    "No deck was written, and any existing file was left alone. Finished sentences are kept, so "
    "you can run it again. --no-ai makes a deck with no sentences, but importing that removes "
    "existing sentences and their sound from those notes if they are already in Anki."
)


class NoAudioError(Exception):
    """Some sound can't be made and the user hasn't agreed to go without it, or the voice doesn't
    exist, so there should be no deck (D44, D51)."""

    def __init__(self, message: str, kind: NoAudioKind) -> None:
        super().__init__(message)
        self.kind = kind


_BLANK_AUDIO_WARNING = (
    "Importing this deck removes existing sound from those notes if they are already in Anki."
)
_WITHOUT_SOUND = (
    "No deck was written, and any existing file was left alone. Finished clips are kept, so you "
    "can run it again. To make the deck without the missing sound, add --allow-missing-sound: "
    "importing that deck removes existing sound from those notes if they are already in Anki. "
    "--no-audio leaves out all sound."
)


class _WatchedPacer(Pacer):
    """Asks the watcher before every request, retries included."""

    def __init__(self, limit: int | None, watcher: Watcher) -> None:
        super().__init__(limit, sleep=watcher.pause)
        self._watcher = watcher

    def wait(self) -> None:
        self._watcher.before_request()
        super().wait()


class _WatchedAI:
    """Asks the watcher before every request, and says which step it is for."""

    def __init__(self, backend: AIBackend, watcher: Watcher) -> None:
        self.model = backend.model
        self._backend = backend
        self._watcher = watcher

    def complete(self, system: str, payload: str, schema: type[T]) -> T:
        self._watcher.before_request()
        self._watcher.stage("words" if system == RESOLVE_SYSTEM else "sentences")
        return self._backend.complete(system, payload, schema)


class Sound:
    """The voice service for one deck, and whether it is working."""

    def __init__(
        self,
        service: VoiceService,
        options: DeckOptions,
        *,
        voice: str | None = None,
        chars: CharBudget | None = None,
        watcher: Watcher | None = None,
    ) -> None:
        """Raises ValueError if `voice` can't be one."""
        self.service = service
        self.voice = service.choose_voice(voice)
        self.chars = chars or CharBudget(DEFAULT_MAX_TTS_CHARS)
        self._options = options
        self._watcher = watcher or Watcher()
        self._unavailable: str | None = None
        self._checked = False

    def check(self, notes: Sequence[NoteData]) -> None:
        """Called before each time the AI is paid, with the notes known so far. Raises NoAudioError
        if there would be no deck."""
        if not self._options.allow_missing_sound:
            self._require_room(notes)
        if not self._checked:
            self._check_service()
            self._checked = True

    def _require_room(self, notes: Sequence[NoteData]) -> None:
        """The words alone must fit. The sentences aren't written yet, so they can't be counted."""
        plan = plan_audio(notes, self.service, self.voice)
        words = [clip for note in plan.notes for clip in note.words]
        missing = missing_clips(words, AudioCache(self._options.audio_cache))
        chars = sum(clip.chars for clip in missing)
        if chars > self.chars.max_chars - self.chars.used:
            room = f"--max-tts-chars allows {self.chars.max_chars}"
            raise self._no_room(chars, room, "cap")
        billed = sum(self.service.billable(self.service.request(clip)) for clip in missing)
        left = self.service.left_this_month()
        if left is not None and billed > left:
            raise self._no_room(billed, f"this month's limit has {left} left", "limit")

    def _no_room(self, chars: int, room: str, kind: NoAudioKind) -> NoAudioError:
        return NoAudioError(
            f"the words alone need {chars} characters of sound, but {room}, so it stopped before "
            f"paying the AI for sentences. {_WITHOUT_SOUND}",
            kind,
        )

    def _check_service(self) -> None:
        try:
            self.service.check(self.voice)
        except TTSVoiceRejected as err:
            raise self._wrong_voice(str(err)) from None
        except (
            TTSCredentialsError,
            TTSRateLimited,
            TTSRefused,
            TTSRequestFailed,
            MonthlyLimitReached,
        ) as err:
            if not self._options.allow_missing_sound:
                raise NoAudioError(
                    f"sound isn't working, so nothing was sent to the AI ({err}). {_WITHOUT_SOUND}",
                    "limit" if isinstance(err, MonthlyLimitReached) else "off",
                ) from None
            self._unavailable = str(err)
            self._watcher.notice(f"Sound isn't working, going on without it: {err}")

    def _wrong_voice(self, reason: str) -> NoAudioError:
        return NoAudioError(
            f"{reason}: check --voice or AZURE_SPEECH_VOICE. No deck was written.", "voice"
        )

    def add_to(
        self, notes: list[NoteData]
    ) -> tuple[list[Path], SynthOutcome, list[str], list[str]]:
        """Make or reuse the audio for `notes`. Returns the files to pack into the deck, how it
        went, the words with some sound missing, and those whose stress the voice chose."""
        plan = plan_audio(notes, self.service, self.voice)
        outcome = synthesize(
            plan.clips,
            self.service,
            AudioCache(self._options.audio_cache),
            self.chars,
            pacer=_WatchedPacer(self.service.requests_per_minute, self._watcher),
            progress=self._watcher.clip_done,
            on_wait=self._watcher.waiting,
            unavailable=self._unavailable,
        )
        if self.voice in outcome.rejected_voices:
            raise self._wrong_voice(
                next(r for c, r in outcome.failed.items() if c.voice == self.voice)
            )
        media, incomplete = attach_audio(notes, plan, outcome)
        if plan.unverified_stress:
            self._watcher.notice(
                "No usable Wiktionary IPA, so the voice chose the stress: "
                + ", ".join(plan.unverified_stress)
            )
        if outcome.capped:
            self._watcher.notice(f"--max-tts-chars reached: {len(outcome.capped)} clip(s) not made")
        for clip, reason in outcome.failed.items():
            if reason != outcome.stopped:
                self._watcher.notice(f"Audio failed ({reason}): {clip.body}")
        if incomplete:
            self._watcher.notice(
                f"Audio missing on {len(incomplete)} note(s): {', '.join(incomplete)}"
            )
            if not self._options.allow_missing_sound:
                raise NoAudioError(_why_missing(outcome), _kind(outcome))
            self._watcher.notice(
                f"{_BLANK_AUDIO_WARNING} Run again to fill the gaps; finished clips are cached."
            )
        return media, outcome, incomplete, plan.unverified_stress


def _why_missing(outcome: SynthOutcome) -> str:
    if outcome.error is not None:
        return f"{outcome.error}. {_WITHOUT_SOUND}"
    reasons = list(dict.fromkeys(outcome.failed.values()))
    if outcome.capped:
        reasons.append("--max-tts-chars reached")
    what = "some audio could not be made" if outcome.files else "no audio could be made"
    return f"{what} ({'; '.join(reasons)}). {_WITHOUT_SOUND}"


def _kind(outcome: SynthOutcome) -> NoAudioKind:
    if isinstance(outcome.error, MonthlyLimitReached):
        return "limit"
    if outcome.stopped is not None:
        return "off"
    return "cap" if outcome.capped else "missing"


def check_folders(options: DeckOptions, *, sound: bool) -> None:
    """Before anything is paid for (D58). Raises FolderError."""
    require_deck(options.out)
    if not options.no_ai:
        require_file(options.ai_cache, "keeping the sentences")
    if sound:
        require_folder(options.audio_cache, "keeping the sound")


def make_deck(
    text: str,
    options: DeckOptions,
    *,
    ai: AIBackend,
    sound: Sound | None,
    calls: CallBudget,
    watcher: Watcher | None = None,
) -> DeckResult:
    """Make the deck and save it to `options.out`. If this raises, nothing was saved and a deck
    already there is unchanged; finished sentences and clips are cached."""
    watcher = watcher or Watcher()
    flags = options.flags
    lemmatizer = Lemmatizer()
    lemmas = extract_lemmas(
        text, lemmatizer, keep_stopwords=flags.keep_stopwords, keep_names=flags.keep_names
    )
    report: AIReport | None = None
    calls.pause = watcher.pause
    with WiktionaryDB(options.db) as db:
        if options.no_ai:
            notes, skipped = build_notes(
                resolve_occurrences(lemmas),
                db,
                keep_stopwords=flags.keep_stopwords,
                keep_names=flags.keep_names,
            )
        else:
            with AICache(options.ai_cache) as cache:
                notes, skipped, report = make_notes_with_ai(
                    lemmas,
                    db,
                    _WatchedAI(ai, watcher),
                    cache,
                    calls,
                    lemmatizer,
                    flags,
                    before_paying=None if sound is None else sound.check,
                )
    if skipped:
        watcher.notice(
            f"Skipped {len(skipped)} words with no Wiktionary entry: {', '.join(skipped)}"
        )
    if not notes and report is not None and report.left_out:
        raise NoNotesError(
            f"the AI gave no valid sentence for any word: {listed(report.left_out)}. "
            f"{WITHOUT_SENTENCES}",
            report.left_out,
        )
    if not notes:
        raise NoNotesError("no notes to write")
    result = DeckResult(notes, skipped, report)
    if options.no_ai:
        watcher.notice(f"No sentences (--no-ai): {_NO_AI_WARNING}")
    if sound is None:
        watcher.notice(f"No audio (--no-audio). {_BLANK_AUDIO_WARNING}")
    else:
        watcher.stage("sound")
        result.media, result.outcome, result.incomplete, result.unverified_stress = sound.add_to(
            notes
        )
    watcher.before_request()
    watcher.stage("saving")
    try:
        write_apkg(notes, options.out, options.deck_name, result.media, autoplay=options.autoplay)
    except (OSError, sqlite3.Error) as err:  # genanki puts the deck together in a database
        raise SaveError(
            f"the deck couldn't be saved to {options.out} ({err}). Any existing file was left "
            "alone. Finished sentences and clips are kept, so you can run it again"
        ) from None
    return result
