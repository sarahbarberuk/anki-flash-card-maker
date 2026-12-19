"""Lemma candidates + Wiktionary entries → note data and HTML card fields.

Ambiguous words take pymorphy3's top-scored reading until phase 3 (docs/decisions.md D24).
Lemmas with no Wiktionary entry are skipped and reported (D26). Field layout: D25.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from html import escape

from anki_flashcard_maker.normalize import strip_stress
from anki_flashcard_maker.pipeline import LemmaEntry, Occurrence
from anki_flashcard_maker.stopwords import is_stopword
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB
from anki_flashcard_maker.wiktionary.models import Entry

FIELDS = (
    "Lemma",
    "Glosses",
    "PartOfSpeech",
    "AspectPartners",
    "FormsSeen",
    "Sentence",
    "Etymology",
    "Ancestor",
    "PIE",
    "Cognates",
)

# Display names for the language codes D15 ranks, plus a few common ones.
# Any other code is shown as Wiktionary gives it.
LANG_NAMES = {
    "ine-pro": "Proto-Indo-European",
    "ine-bsl-pro": "Proto-Balto-Slavic",
    "ine-sla-pro": "Proto-Balto-Slavic",
    "sla-pro": "Proto-Slavic",
    "orv": "Old East Slavic",
    "cu": "Old Church Slavonic",
    "zle-ort": "Old Ruthenian",
    "en": "English",
    "fr": "French",
    "de": "German",
    "la": "Latin",
    "grc": "Ancient Greek",
    "it": "Italian",
    "nl": "Dutch",
    "pl": "Polish",
    "tr": "Turkish",
    "uk": "Ukrainian",
}


@dataclass(slots=True)
class NoteData:
    """One note: a lemma, its Wiktionary entries and where it was seen."""

    lemma: str
    entries: tuple[Entry, ...]
    occurrences: list[Occurrence] = field(default_factory=list)
    ambiguous: bool = False

    @property
    def forms_seen(self) -> list[str]:
        return list(dict.fromkeys(o.surface.lower() for o in self.occurrences))


@dataclass(slots=True)
class _Pending:
    occurrences: list[Occurrence]
    ambiguous: bool


def build_notes(
    lemma_entries: Iterable[LemmaEntry], db: WiktionaryDB
) -> tuple[list[NoteData], list[str]]:
    """Return notes in order of first appearance, and the lemmas with no Wiktionary entry."""
    pending: dict[str, _Pending] = {}
    for le in lemma_entries:
        lemma = le.options[0].lemma
        if is_stopword(lemma):
            continue
        p = pending.setdefault(lemma, _Pending([], False))
        p.occurrences.extend(le.occurrences)
        p.ambiguous = p.ambiguous or le.ambiguous

    notes: list[NoteData] = []
    skipped: list[str] = []
    for lemma, p in pending.items():
        entries = db.lookup(lemma)
        if not entries:
            skipped.append(lemma)
            continue
        notes.append(NoteData(lemma, tuple(entries), p.occurrences, p.ambiguous))
    return notes, skipped


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code, code)


def _pos(e: Entry) -> str:
    return f"{e.pos}, {e.aspect}" if e.aspect else e.pos


def _glosses(e: Entry) -> str:
    if not e.glosses:
        return ""
    return "<ol>" + "".join(f"<li>{escape(g)}</li>" for g in e.glosses) + "</ol>"


def _partners(e: Entry) -> str:
    return ", ".join(f"{escape(p.partner)} ({p.relation})" for p in e.aspect_partners)


def _etymology(e: Entry) -> str:
    return escape(e.etymology_text).replace("\n", "<br>") if e.etymology_text else ""


def _ancestor(e: Entry) -> str:
    a = e.ancestor
    return f"{escape(lang_name(a.lang))} <i>{escape(a.term)}</i>" if a else ""


def _pie(e: Entry) -> str:
    return ", ".join(f"<i>{escape(p.form)}</i> ({p.kind})" for p in e.pie_forms)


def _cognates(e: Entry) -> str:
    parts = []
    for c in e.cognates:
        text = f"{escape(lang_name(c.lang))} <i>{escape(c.alt or c.term)}</i>"
        if c.transliteration:
            text += f" ({escape(c.transliteration)})"
        if c.gloss:
            text += f" “{escape(c.gloss)}”"
        parts.append(text)
    return ", ".join(parts)


def _per_entry(entries: tuple[Entry, ...], render: Callable[[Entry], str]) -> str:
    """One entry: its content. Several: each non-empty block headed by stressed form + POS."""
    if len(entries) == 1:
        return render(entries[0])
    blocks = []
    for e in entries:
        content = render(e)
        if content:
            head = f'<div class="sub">{escape(e.stressed)} · {escape(_pos(e))}</div>'
            blocks.append(f'<div class="entry">{head}{content}</div>')
    return "".join(blocks)


def _sentence(note: NoteData) -> str:
    if not note.occurrences:
        return ""
    first = note.occurrences[0]
    pattern = re.compile(rf"(?<!\w){re.escape(first.surface)}(?!\w)")
    m = pattern.search(first.sentence)
    if not m:
        return escape(first.sentence)
    s = first.sentence
    return f"{escape(s[: m.start()])}<b>{escape(m.group())}</b>{escape(s[m.end() :])}"


def headword(entries: Iterable[Entry]) -> str:
    """Distinct stressed forms joined by " / ". An unmarked form (стать, a monosyllable)
    is left out when a marked form of the same word (ста́ть) is already there."""
    forms = list(dict.fromkeys(e.stressed for e in entries))
    marked = {strip_stress(f) for f in forms if strip_stress(f) != f}
    return " / ".join(f for f in forms if f != strip_stress(f) or f not in marked)


def render_fields(note: NoteData) -> dict[str, str]:
    """HTML for each field in `FIELDS`; empty string where there is no data."""
    entries = note.entries
    many = len(entries) > 1
    return {
        "Lemma": escape(headword(entries)),
        "Glosses": _per_entry(entries, _glosses),
        # With several entries each block's heading already names the part of speech.
        "PartOfSpeech": "" if many else escape(_pos(entries[0])),
        "AspectPartners": _per_entry(entries, _partners),
        "FormsSeen": escape(", ".join(note.forms_seen)),
        "Sentence": _sentence(note),
        "Etymology": _per_entry(entries, _etymology),
        "Ancestor": _per_entry(entries, _ancestor),
        "PIE": _per_entry(entries, _pie),
        "Cognates": _per_entry(entries, _cognates),
    }
