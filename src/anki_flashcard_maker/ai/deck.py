"""The AI steps of `ankimaker deck`: resolve ambiguous words, then write example sentences.

Resolution runs first because it decides which notes exist. Both steps share one
`CallBudget` (--max-api-calls) and one cache (docs/decisions.md D32–D34). If the AI fails or the
cap stops it there are no notes at all, and a word it gives no valid sentence is left out (D58).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from anki_flashcard_maker.ai.batch import BatchOutcome, CallBudget, plan_payloads, run_batched
from anki_flashcard_maker.ai.cache import JSON, AICache, cache_key
from anki_flashcard_maker.ai.client import AIBackend, CheckFirst
from anki_flashcard_maker.ai.examples import (
    example_item,
    example_items,
    example_task,
    to_card_example,
)
from anki_flashcard_maker.ai.prompts import EXAMPLE_SYSTEM, RESOLVE_SYSTEM
from anki_flashcard_maker.ai.resolve import RESOLVE_TASK, resolution_items
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import NoteData, build_notes
from anki_flashcard_maker.pipeline import LemmaEntry
from anki_flashcard_maker.resolution import OccurrenceKey, resolve_occurrences
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB


class AIStopped(Exception):
    """The AI failed or the call cap was reached, so there should be no deck (D58)."""

    def __init__(self, message: str, kind: Literal["failed", "cap"]) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(slots=True)
class AIReport:
    calls: int = 0
    hits: int = 0
    resolve_items: int = 0
    resolved_by_ai: int = 0
    resolve_failed: int = 0
    examples_added: int = 0
    # (lemma, reason) for words left out because the AI gave no valid sentence, twice.
    left_out: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class FilterFlags:
    keep_stopwords: bool = False
    keep_names: bool = False


def _require_finished(outcome: BatchOutcome, budget: CallBudget, what: str) -> None:
    if outcome.call_error is not None:
        raise AIStopped(f"the AI isn't working ({outcome.call_error})", "failed")
    if outcome.capped:
        raise AIStopped(
            f"--max-api-calls {budget.max_calls} was reached with {len(outcome.capped)} {what} "
            "still to do",
            "cap",
        )


def cached_choices(
    keyed: Sequence[tuple[OccurrenceKey, JSON]], cache: AICache, model: str
) -> dict[OccurrenceKey, str]:
    """The readings the AI has already chosen."""
    choices: dict[OccurrenceKey, str] = {}
    for key, item in keyed:
        hit = cache.get(cache_key(RESOLVE_TASK.name, RESOLVE_TASK.prompt_version, model, item))
        if hit is not None:
            choices[key] = str(hit["lemma"])
    return choices


def make_notes_with_ai(
    lemmas: Sequence[LemmaEntry],
    db: WiktionaryDB,
    backend: AIBackend,
    cache: AICache,
    budget: CallBudget,
    lemmatizer: Lemmatizer,
    flags: FilterFlags,
    before_paying: Callable[[Sequence[NoteData]], None] | None = None,
) -> tuple[list[NoteData], list[str], AIReport]:
    """The notes, each with its sentence, and the words with no Wiktionary entry. Raises AIStopped
    if the AI can't finish.

    `before_paying` is called before each step that sends anything, with the notes certain by then
    (before the readings are chosen, that leaves out words that need one). If it raises, that step
    sends nothing."""
    report = AIReport()
    keyed = resolution_items(lemmas, db)

    def build(
        choices: Mapping[OccurrenceKey, str], *, only_certain: bool = False
    ) -> tuple[list[NoteData], list[str]]:
        resolved = resolve_occurrences(lemmas, choices)
        return build_notes(
            [r for r in resolved if r.how != "top"] if only_certain else resolved,
            db,
            keep_stopwords=flags.keep_stopwords,
            keep_names=flags.keep_names,
        )

    def checked(certain: Callable[[], Sequence[NoteData]]) -> AIBackend:
        if before_paying is None:
            return backend
        return CheckFirst(backend, lambda: before_paying(certain()))

    outcome = run_batched(
        RESOLVE_TASK,
        [item for _, item in keyed],
        checked(lambda: build(cached_choices(keyed, cache, backend.model), only_certain=True)[0]),
        cache,
        budget,
    )
    _require_finished(outcome, budget, "ambiguous word(s)")
    choices: dict[OccurrenceKey, str] = {
        keyed[i][0]: str(result["lemma"]) for i, result in outcome.results.items()
    }
    report.calls += outcome.calls
    report.hits += outcome.hits
    report.resolve_items = len(keyed)
    report.resolved_by_ai = len(outcome.results)
    report.resolve_failed = len(outcome.failed)

    notes, skipped = build(choices)
    items = example_items(notes)
    outcome = run_batched(example_task(lemmatizer), items, checked(lambda: notes), cache, budget)
    _require_finished(outcome, budget, "example sentence(s)")
    report.calls += outcome.calls
    report.hits += outcome.hits
    for i, result in outcome.results.items():
        notes[i].example = to_card_example(result)
    report.examples_added = len(outcome.results)
    report.left_out = [(notes[i].lemma, r) for i, r in sorted(outcome.failed.items())]
    return [n for n in notes if n.example is not None], skipped, report


def dry_run_text(
    lemmas: Sequence[LemmaEntry],
    db: WiktionaryDB,
    cache: AICache,
    model: str,
    max_calls: int,
    lemmatizer: Lemmatizer,
    flags: FilterFlags,
) -> tuple[str, list[NoteData]]:
    """What a real run would send, without calling the API or writing anything, and the
    notes as far as they are known (with the example sentences already cached)."""
    keyed = resolution_items(lemmas, db)
    r_hits, r_payloads = plan_payloads(RESOLVE_TASK, model, [it for _, it in keyed], cache)

    # Ambiguous words not in the cache are assumed to take the top reading here.
    notes, _ = build_notes(
        resolve_occurrences(lemmas, cached_choices(keyed, cache, model)),
        db,
        keep_stopwords=flags.keep_stopwords,
        keep_names=flags.keep_names,
    )
    task = example_task(lemmatizer)
    e_hits, e_payloads = plan_payloads(task, model, example_items(notes), cache)

    for note in notes:
        key_ = cache_key(task.name, task.prompt_version, model, example_item(note))
        if (hit := cache.get(key_)) is not None:
            note.example = to_card_example(hit)

    total = len(r_payloads) + len(e_payloads)
    lines = [
        f"Dry run: no API call is made and no deck is written. Model: {model}.",
        f"Ambiguous occurrences: {len(keyed)} ({r_hits} cached), {len(r_payloads)} call(s).",
        f"Notes needing an example: {len(notes)} ({e_hits} cached), {len(e_payloads)} call(s).",
    ]
    if len(keyed) - r_hits:
        lines.append(
            f"The example list assumes the top reading for the {len(keyed) - r_hits} "
            "uncached ambiguous occurrence(s); the AI may choose differently."
        )
    cap_note = "within" if total <= max_calls else "OVER"
    lines.append(
        f"First-attempt calls: {total}, {cap_note} the cap of {max_calls} "
        "(failed example sentences are retried once, which may add calls)."
    )
    if total > max_calls:
        lines.append("No deck would be written: raise --max-api-calls, or run it more than once.")
    for title, system, payloads in (
        ("Resolve ambiguous words", RESOLVE_SYSTEM, r_payloads),
        ("Example sentences", EXAMPLE_SYSTEM, e_payloads),
    ):
        if not payloads:
            continue
        lines.append(f"\n=== {title}: system prompt ===\n{system}")
        for n, payload in enumerate(payloads, start=1):
            lines.append(f"\n--- {title}: call {n} of {len(payloads)} ---\n{payload}")
    return "\n".join(lines), notes
