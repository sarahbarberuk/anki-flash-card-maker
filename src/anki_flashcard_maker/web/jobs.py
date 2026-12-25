"""Checking texts and making decks for the page. One deck is made at a time, by a thread of the
server's own, so closing the page changes nothing (D53)."""

from __future__ import annotations

import fcntl
import json
import math
import os
import sys
import threading
import time
import traceback
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from anki_flashcard_maker.ai.batch import CallBudget
from anki_flashcard_maker.ai.cache import DEFAULT_CACHE_PATH
from anki_flashcard_maker.ai.client import AIBackend, AICredentialsError, AnthropicBackend
from anki_flashcard_maker.ai.deck import AIStopped
from anki_flashcard_maker.audio.cache import DEFAULT_AUDIO_DIR
from anki_flashcard_maker.audio.client import AzureBackend
from anki_flashcard_maker.audio.synth import CharBudget
from anki_flashcard_maker.audio.voice import VoiceService
from anki_flashcard_maker.folders import FolderError
from anki_flashcard_maker.making import (
    DeckCancelled,
    DeckOptions,
    DeckResult,
    NoAudioError,
    NoNotesError,
    SaveError,
    Sound,
    Stage,
    Watcher,
    check_folders,
    make_deck,
)
from anki_flashcard_maker.notes import headword
from anki_flashcard_maker.planning import Plan, PlanError, plan_deck
from anki_flashcard_maker.usage import (
    MonthlyLimitReached,
    SpendingError,
    UsageLedger,
    limits_end,
    load_limits,
)
from anki_flashcard_maker.web import messages
from anki_flashcard_maker.web.messages import Message
from anki_flashcard_maker.wiktionary.lookup import DEFAULT_DB_PATH, OutdatedDatabaseError

WEB_FOLDER = Path.home() / ".local/state/ankimaker/web"
DEFAULT_NAME = "Russian"
MAX_NAME_CHARS = 100
CHECKS_KEPT = 20
SOUND_CHECK_SECONDS = 300.0
_SECRETS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AZURE_SPEECH_KEY", "APP_PASSWORD")

State = Literal["running", "done", "failed", "cancelled"]


class AlreadyRunning(Exception):
    """Another copy of the app is making decks in this folder."""


class Refused(Exception):
    """What was asked can't be done now."""

    def __init__(self, message: Message) -> None:
        super().__init__(message.title)
        self.message = message


def without_secrets(text: str) -> str:
    for name in _SECRETS:
        if value := os.environ.get(name, "").strip():
            text = text.replace(value, "[hidden]")
    return text


def _print(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


@dataclass(slots=True)
class _Check:
    text: str
    name: str
    # Shared by every try at this deck, so together they can't use more than the page showed.
    calls: CallBudget
    chars: CharBudget


@dataclass(slots=True)
class Job:
    id: str
    name: str
    text: str
    state: State = "running"
    stage: Stage | None = None
    done: int = 0
    total: int = 0
    minutes_left: int | None = None
    waiting: bool = False
    stopping: bool = False
    problem: dict[str, Any] | None = None
    result: dict[str, Any] | None = None

    def as_json(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__slots__}


@dataclass(slots=True, eq=False)
class _JobWatcher(Watcher):
    job: Job
    per_minute: int | None
    tell: Callable[[str], None]
    stop: threading.Event = field(default_factory=threading.Event)

    def notice(self, text: str) -> None:
        self.tell(text)

    def stage(self, stage: Stage) -> None:
        self.job.stage = stage
        self.job.done = self.job.total = 0
        self.job.minutes_left = None

    def clip_done(self, done: int, total: int) -> None:
        self.job.done, self.job.total = done, total
        if self.per_minute:
            self.job.minutes_left = math.ceil((total - done) / self.per_minute)

    def waiting(self, seconds: float, asked: float | None) -> None:
        self.job.waiting = True

    def before_request(self) -> None:
        self.job.waiting = False
        if self.stop.is_set():
            raise DeckCancelled

    def pause(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise DeckCancelled


class Workshop:
    """What the page can ask for. Raises AlreadyRunning if another copy has the folder."""

    def __init__(
        self,
        folder: Path = WEB_FOLDER,
        *,
        db: Path = DEFAULT_DB_PATH,
        ai_cache: Path = DEFAULT_CACHE_PATH,
        audio_cache: Path = DEFAULT_AUDIO_DIR,
        tell: Callable[[str], None] = _print,
    ) -> None:
        self._folder, self._db = folder, db
        self._ai_cache, self._audio_cache = ai_cache, audio_cache
        self._tell = tell
        folder.mkdir(parents=True, exist_ok=True)
        self._running_copy = (folder / "running").open("w")
        try:
            fcntl.flock(self._running_copy, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._running_copy.close()
            raise AlreadyRunning from None
        self._lock = threading.Lock()
        self._checks: OrderedDict[str, _Check] = OrderedDict()
        self._thread: threading.Thread | None = None
        self._watcher: _JobWatcher | None = None
        self._closing = False
        self._sound_lock = threading.Lock()
        self._sound: tuple[float, bool] | None = None
        self._job = self._load()

    # The services. Each deck gets its own.

    def ai(self) -> AIBackend:
        return AnthropicBackend()

    def voice(self) -> VoiceService:
        return AzureBackend()

    def options(self, out: Path, name: str = DEFAULT_NAME, *, without: bool = False) -> DeckOptions:
        return DeckOptions(
            out=out,
            deck_name=name,
            db=self._db,
            ai_cache=self._ai_cache,
            audio_cache=self._audio_cache,
            allow_missing_sound=without,
        )

    def tell(self, text: str) -> None:
        """For whoever started the app. Keys are taken out."""
        self._tell(without_secrets(text))

    # What is remembered across restarts

    def _load(self) -> Job | None:
        try:
            job = Job(**json.loads((self._folder / "deck.json").read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError) as err:
            self.tell(f"The last deck's details can't be read, so they are ignored: {err}")
            return None
        if job.state == "running":
            job = Job(job.id, job.name, job.text, "failed")
            job.problem = messages.UNFINISHED.as_json()
        if job.state == "done" and not self._deck_path(job.id).is_file():
            return None
        return job

    def _remember(self) -> None:
        """Failing to is not worth losing a deck over."""
        path = self._folder / "deck.json"
        try:
            if self._job is None:
                path.unlink(missing_ok=True)
                return
            part = path.with_name("deck.json.part")
            part.write_text(json.dumps(self._job.as_json(), ensure_ascii=False), encoding="utf-8")
            part.replace(path)
        except OSError as err:
            self.tell(f"The deck's details can't be saved: {err}")

    def _deck_path(self, job_id: str) -> Path:
        return self._folder / f"deck-{job_id}.apkg"

    # Asked for by the page

    def state(self) -> dict[str, Any]:
        try:
            left: int | None = _percent_left()
        except SpendingError as err:
            self.tell(f"error: {err}")
            left = None
        with self._lock:
            return {
                "percent_left": left,
                "sound_works": self._sound[1] if self._sound else None,  # as last known
                "job": self._job.as_json() if self._job else None,
            }

    def sound_works(self) -> bool:
        """Asks the voice service, which is free, at most every few minutes."""
        with self._sound_lock:
            now = time.monotonic()
            if self._sound is None or now - self._sound[0] > SOUND_CHECK_SECONDS:
                service, works = self.voice(), True
                try:
                    service.check(service.choose_voice(None))
                except SpendingError:
                    pass  # the page shows what is left; the service itself wasn't asked
                except Exception as err:
                    self.tell(f"Sound isn't working: {err}")
                    works = False
                self._sound = now, works
            return self._sound[1]

    def check(self, text: str, name: str) -> dict[str, Any]:
        name = " ".join(name.split())[:MAX_NAME_CHARS] or DEFAULT_NAME
        try:
            plan = plan_deck(text, self.options(Path()), self.ai(), self.voice())
        except PlanError as err:
            raise Refused(_plan_message(err, text)) from None
        except Exception as err:
            raise Refused(self._explain(err)) from None
        calls, chars = plan.budgets()
        check_id = uuid.uuid4().hex
        with self._lock:
            self._checks[check_id] = _Check(text, name, calls, chars)
            while len(self._checks) > CHECKS_KEPT:
                self._checks.popitem(last=False)
        return {"check": check_id, "name": name, **_plan_json(plan)}

    def make(self, check_id: str, *, without_missing_sound: bool) -> None:
        with self._lock:
            if self._job is not None and self._job.state == "running":
                raise Refused(messages.BUSY)
            check = self._checks.get(check_id)
            if check is None:
                raise Refused(messages.CHECK_AGAIN)
            service = self.voice()
            self._job = Job(uuid.uuid4().hex, check.name, check.text)
            self._watcher = _JobWatcher(self._job, service.requests_per_minute, self.tell)
            self._remember()
            self._thread = threading.Thread(
                target=self._run,
                args=(self._job, check, service, self._watcher, without_missing_sound),
                daemon=True,
            )
            self._thread.start()

    def cancel(self) -> None:
        with self._lock:
            if self._job is not None and self._job.state == "running" and self._watcher:
                self._job.stopping = True
                self._watcher.stop.set()

    def clear(self) -> None:
        """Forget the last deck, to start another."""
        with self._lock:
            if self._job is not None and self._job.state != "running":
                self._job = None
                self._remember()

    def finished_deck(self, job_id: str) -> tuple[Path, str] | None:
        """The file and the name to download it under."""
        with self._lock:
            job = self._job
        if job is None or job.id != job_id or job.state != "done":
            return None
        name = "".join("-" if c in '\\/:*?"<>|' or not c.isprintable() else c for c in job.name)
        return self._deck_path(job.id), f"{name.strip('. ') or DEFAULT_NAME}.apkg"

    def close(self) -> None:
        """Stop, leaving an unfinished deck marked as such for next time."""
        with self._lock:
            self._closing = True
            if self._watcher is not None:
                self._watcher.stop.set()
        if self._thread is not None:
            self._thread.join(10)
        self._running_copy.close()

    # Making one deck

    def _run(
        self, job: Job, check: _Check, service: VoiceService, watcher: _JobWatcher, without: bool
    ) -> None:
        state: State = "failed"
        problem: Message | None = None
        result: dict[str, Any] | None = None
        path = self._deck_path(job.id)
        self.tell(f"Making the deck {job.name!r}")
        try:
            options = self.options(path, check.name, without=without)
            sound = Sound(service, options, chars=check.chars, watcher=watcher)
            check_folders(options, sound=True)
            made = make_deck(
                check.text, options, ai=self.ai(), sound=sound, calls=check.calls, watcher=watcher
            )
            state, result = "done", _result_json(made)
            self.tell(f"Made the deck {job.name!r}: {len(made.notes)} card(s)")
        except DeckCancelled:
            state = "cancelled"
            self.tell("Cancelled")
        except Exception as err:
            problem = self._explain(err)
        with self._lock:
            if self._closing and state == "cancelled":
                return  # still marked as running on disk, so the next start says it wasn't finished
            job.stage, job.stopping, job.waiting = None, False, False
            job.done = job.total = 0
            job.minutes_left = None
            job.problem = problem.as_json() if problem else None
            job.result = result
            job.state = state
            self._remember()
        if state == "done":
            for old in self._folder.glob("deck-*.apkg"):
                if old != path:
                    old.unlink(missing_ok=True)

    def _explain(self, err: Exception) -> Message:
        """What to tell the user. The terminal gets the technical reason."""
        message = _message_for(err)
        if message is messages.UNEXPECTED:
            self.tell("".join(traceback.format_exception(err)))
        else:
            self.tell(f"error: {err}")
        if isinstance(err, NoAudioError) and err.kind == "off":
            with self._sound_lock:
                self._sound = time.monotonic(), False
        return message


def _message_for(err: Exception) -> Message:
    match err:
        case NoAudioError(kind="limit"):
            return messages.limit(limits_end(), without_sound=True)
        case NoAudioError(kind="off"):
            return messages.SOUND_OFF
        case NoAudioError(kind="missing"):
            return messages.SOME_SOUND_MISSING
        case NoAudioError(kind="cap") | AIStopped(kind="cap"):
            return messages.TOO_MANY_TRIES
        case MonthlyLimitReached():
            return messages.limit(limits_end())
        case SpendingError():
            return messages.USAGE_UNKNOWN
        case AIStopped() | AICredentialsError():
            return messages.SENTENCES_OFF
        case NoNotesError() if err.left_out:
            return messages.NO_SENTENCES
        case NoNotesError():
            return messages.NOT_IN_DICTIONARY
        case SaveError():
            return messages.CANT_SAVE
        # The voice doesn't exist, a folder can't be written to, or there is no dictionary.
        case NoAudioError() | FolderError() | FileNotFoundError() | OutdatedDatabaseError():
            return messages.NEEDS_SETTING_UP
        case ValueError() if "voice" in str(err):
            return messages.NEEDS_SETTING_UP
    return messages.UNEXPECTED


def _plan_message(err: PlanError, text: str) -> Message:
    match err.kind:
        case "empty":
            return messages.EMPTY
        case "no_russian":
            return messages.NO_RUSSIAN
        case "only_common":
            return messages.ONLY_COMMON
        case "not_in_dictionary":
            return messages.NOT_IN_DICTIONARY
        case "too_long":
            return messages.too_long(len(text))
        case "limit":
            return messages.limit(limits_end())


def _percent(part: int, whole: int) -> float:
    return 100 * part / whole if whole else 0.0


def _percent_left() -> int:
    """Of the monthly limits, whichever has less left. Rounded down."""
    ledger, limits = UsageLedger(), load_limits()
    return math.floor(min(_percent(ledger.left(s), limits.of(s)) for s in ("anthropic", "azure")))


def _plan_json(plan: Plan) -> dict[str, Any]:
    limits = load_limits()
    money, chars = limits.of("anthropic"), limits.of("azure")
    most = max(_percent(plan.money, money), _percent(plan.chars, chars))
    return {
        "words": [{"ru": word, "en": meaning} for word, meaning in plan.words],
        "undecided": plan.undecided,
        "not_found": plan.not_found,
        "minutes": max(1, math.ceil(plan.seconds / 60)),
        "most": {"sentences": plan.money, "sound": plan.chars},
        "left": {"sentences": plan.money_left, "sound": plan.chars_left},
        "percent": {"left": _percent_left(), "most": math.ceil(most)},
        "sound_wont_fit": plan.sound_wont_fit,
        "might_not_fit": plan.might_not_fit,
    }


def _result_json(made: DeckResult) -> dict[str, Any]:
    words = {n.lemma: headword(n.entries) for n in made.notes}
    return {
        "cards": len(made.notes),
        "left_out": [lemma for lemma, _ in made.report.left_out] if made.report else [],
        "not_found": made.skipped,
        "missing_sound": [words[lemma] for lemma in made.incomplete],
        "unsure_stress": made.unverified_stress,
    }
