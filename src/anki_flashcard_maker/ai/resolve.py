"""Resolve ambiguous words from their sentence with the AI (docs/decisions.md D32).

One item per distinct (word, sentence) occurrence. The AI must answer with one of
pymorphy3's lemma options; anything else is rejected and the occurrence falls back to the
top-scored reading (resolution.py).
"""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel

from anki_flashcard_maker.ai.batch import ResultBatch, TaskSpec
from anki_flashcard_maker.ai.cache import JSON
from anki_flashcard_maker.ai.prompts import RESOLVE_PROMPT_VERSION, RESOLVE_SYSTEM
from anki_flashcard_maker.lemmatize import LemmaOption
from anki_flashcard_maker.notes import short_answer
from anki_flashcard_maker.pipeline import LemmaEntry
from anki_flashcard_maker.resolution import OccurrenceKey, occurrence_key
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB

NO_ENTRY = "(no dictionary entry)"


class LemmaChoice(BaseModel):
    id: str
    lemma: str


class LemmaChoices(ResultBatch):
    results: list[LemmaChoice]


def _validate(item: JSON, result: JSON) -> JSON | str:
    lemma = str(result.get("lemma", "")).strip()
    if lemma not in {o["lemma"] for o in item["options"]}:
        return f"chose {lemma!r}, not one of the options"
    return {"lemma": lemma}


RESOLVE_TASK = TaskSpec(
    name="resolve",
    prompt_version=RESOLVE_PROMPT_VERSION,
    system=RESOLVE_SYSTEM,
    schema=LemmaChoices,
    validate=_validate,
    retries=0,
)


def resolution_items(
    lemma_entries: Iterable[LemmaEntry], db: WiktionaryDB
) -> list[tuple[OccurrenceKey, JSON]]:
    """One item per distinct ambiguous occurrence, in text order."""
    meanings: dict[str, str] = {}

    def meaning(lemma: str) -> str:
        if lemma not in meanings:
            meanings[lemma] = short_answer(db.lookup(lemma)) or NO_ENTRY
        return meanings[lemma]

    items: dict[OccurrenceKey, JSON] = {}
    for le in lemma_entries:
        if not le.ambiguous:
            continue
        # Several options can share a lemma (different POS): offer each lemma once.
        options: list[LemmaOption] = []
        for o in le.options:
            if all(o.lemma != seen.lemma for seen in options):
                options.append(o)
        for occ in le.occurrences:
            key = occurrence_key(occ)
            if key in items:
                continue
            items[key] = {
                "word": occ.surface.lower(),
                "sentence": occ.sentence,
                "options": [
                    {"lemma": o.lemma, "pos": o.pos or "", "meaning": meaning(o.lemma)}
                    for o in options
                ],
            }
    return list(items.items())
