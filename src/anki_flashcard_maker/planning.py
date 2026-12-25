"""What a deck will contain and the most it could use, worked out without sending or writing
anything (D59). The deck is then held to those numbers: they are its budgets."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from anki_flashcard_maker.ai.batch import BATCH_SIZE, CallBudget, build_payload
from anki_flashcard_maker.ai.cache import JSON, AICache, cache_key
from anki_flashcard_maker.ai.client import AIBackend, most_cost
from anki_flashcard_maker.ai.deck import cached_choices
from anki_flashcard_maker.ai.examples import example_item, example_task, to_card_example
from anki_flashcard_maker.ai.resolve import RESOLVE_TASK, resolution_items
from anki_flashcard_maker.audio.cache import AudioCache
from anki_flashcard_maker.audio.deck import plan_audio
from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.audio.synth import (
    DEFAULT_MAX_TTS_CHARS,
    MAX_RETRIES,
    CharBudget,
    minimum_seconds,
    missing_clips,
)
from anki_flashcard_maker.audio.voice import VoiceService
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.making import DEFAULT_MAX_API_CALLS, DeckOptions
from anki_flashcard_maker.notes import NoteData, build_notes, headword, short_answer
from anki_flashcard_maker.pipeline import LemmaEntry, extract_lemmas
from anki_flashcard_maker.resolution import (
    OccurrenceKey,
    ResolvedOccurrence,
    occurrence_key,
    resolve_occurrences,
)
from anki_flashcard_maker.tokenize import extract_words
from anki_flashcard_maker.usage import UsageLedger
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB

# About two pages. It keeps a deck within DEFAULT_MAX_API_CALLS and to well under an hour.
MAX_TEXT_CHARS = 3000
# Allowed for each sentence not written yet. They have 5-12 words and average about 40.
SENTENCE_CHARS_MOST = 120
# For the time shown, not a limit: a guess at one AI call.
SECONDS_PER_CALL = 15

PlanErrorKind = Literal[
    "empty", "no_russian", "too_long", "only_common", "not_in_dictionary", "limit"
]


class PlanError(Exception):
    """No deck can be made from this text now."""

    def __init__(self, kind: PlanErrorKind) -> None:
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class Plan:
    # Each card's word with its stress, and its meaning.
    words: list[tuple[str, str]]
    # Words whose reading isn't chosen yet, so they may turn out to be other cards.
    undecided: int
    not_found: list[str]
    seconds: int
    # The most it could use. Money is in millionths of a dollar.
    calls: int
    money: int
    chars: int
    money_left: int
    # None if the voice costs nothing.
    chars_left: int | None
    # The characters it can't do without.
    chars_needed: int

    @property
    def sound_wont_fit(self) -> bool:
        return self.chars_left is not None and self.chars_needed > self.chars_left

    @property
    def might_not_fit(self) -> bool:
        return self.money > self.money_left or (
            self.chars_left is not None and self.chars > self.chars_left
        )

    def budgets(self) -> tuple[CallBudget, CharBudget]:
        return CallBudget(self.calls), CharBudget(self.chars)


def _every_reading(
    lemmas: list[LemmaEntry], choices: dict[OccurrenceKey, str]
) -> list[ResolvedOccurrence]:
    """As resolved so far, with every option of each word still undecided."""
    found = [r for r in resolve_occurrences(lemmas, choices) if r.how != "top"]
    for entry in lemmas:
        for occurrence in entry.occurrences:
            if entry.ambiguous and occurrence_key(occurrence) not in choices:
                found += [ResolvedOccurrence(o, occurrence, "ai") for o in entry.options]
    return found


def _batches(items: int) -> int:
    return math.ceil(items / BATCH_SIZE)


def plan_deck(text: str, options: DeckOptions, ai: AIBackend, voice: VoiceService) -> Plan:
    """Raises PlanError; SpendingError if this month's usage can't be known; FileNotFoundError or
    OutdatedDatabaseError if the dictionary isn't ready."""
    if not text.strip():
        raise PlanError("empty")
    if len(text) > MAX_TEXT_CHARS:
        raise PlanError("too_long")
    if not extract_words(text):
        raise PlanError("no_russian")
    lemmatizer = Lemmatizer()
    lemmas = extract_lemmas(text, lemmatizer)
    if not lemmas:
        raise PlanError("only_common")

    with (
        WiktionaryDB(options.db) as db,
        AICache(options.ai_cache, readonly=True) as cache,
    ):
        keyed = resolution_items(lemmas, db)
        choices = cached_choices(keyed, cache, ai.model)
        likely, not_found = build_notes(resolve_occurrences(lemmas, choices), db)
        if not likely:
            raise PlanError("not_in_dictionary")
        possible, _ = build_notes(_every_reading(lemmas, choices), db)
        unread = [item for key, item in keyed if key not in choices]
        task = example_task(lemmatizer)

        def add_sentences(notes: list[NoteData]) -> list[JSON]:
            """Give the notes their cached sentences; returns what is still to be asked."""
            unwritten = []
            for note in notes:
                item = example_item(note)
                hit = cache.get(cache_key(task.name, task.prompt_version, ai.model, item))
                if hit is None:
                    unwritten.append(item)
                else:
                    note.example = to_card_example(hit)
            return unwritten

        unwritten = add_sentences(possible)
        likely_unwritten = add_sentences(likely)

    first_calls = _batches(len(unread)) + _batches(len(unwritten))
    if first_calls > DEFAULT_MAX_API_CALLS:
        raise PlanError("too_long")
    # Each is tried up to three times, and the sentences that weren't valid are asked for again.
    calls = min(DEFAULT_MAX_API_CALLS, 3 * _batches(len(unread)) + 6 * _batches(len(unwritten)))
    dearest = max(
        (
            most_cost(ai.model, t.system, build_payload(_longest(items)), t.schema)
            for t, items in ((RESOLVE_TASK, unread), (task, unwritten))
            if items
        ),
        default=0,
    )
    ledger = UsageLedger()
    money_left = ledger.left("anthropic")
    if dearest > money_left:
        raise PlanError("limit")

    chosen = voice.choose_voice(None)
    audio_cache = AudioCache(options.audio_cache)

    def missing(notes: list[NoteData]) -> list[Clip]:
        return missing_clips(plan_audio(notes, voice, chosen).clips, audio_cache)

    def chars(clips: list[Clip]) -> int:
        return sum(max(c.chars, voice.billable(voice.request(c))) for c in clips)

    clips = missing(possible)
    most_chars = chars(clips) + len(unwritten) * SENTENCE_CHARS_MOST
    if clips:  # room for the dearest to be sent again if the service asks for a break
        most_chars += MAX_RETRIES * max(chars([c]) for c in clips)
    certain = [n for n in likely if not n.ambiguous]
    needed = chars(missing(certain)) + (1 if likely_unwritten else 0)

    to_make = len(missing(likely)) + len(likely_unwritten)
    return Plan(
        words=[(headword(n.entries), short_answer(n.entries)) for n in likely],
        undecided=len(unread),
        not_found=not_found,
        seconds=(
            first_calls * SECONDS_PER_CALL
            + minimum_seconds(to_make, voice.requests_per_minute)
            + min(to_make, voice.requests_per_minute or to_make) // 2
        ),
        calls=calls,
        money=calls * dearest,
        chars=min(most_chars, DEFAULT_MAX_TTS_CHARS),
        money_left=money_left,
        chars_left=voice.left_this_month(),
        chars_needed=needed,
    )


def _longest(items: list[JSON]) -> list[JSON]:
    """The largest batch there could be of these, whichever ones turn out to be needed."""
    return sorted(items, key=lambda item: len(build_payload([item]).encode()))[-BATCH_SIZE:]
