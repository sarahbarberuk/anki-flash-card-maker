"""Lemma candidates + Wiktionary entries → note data and HTML card fields.

Ambiguous words take pymorphy3's top-scored reading until phase 3 (docs/decisions.md D24).
Lemmas with no Wiktionary entry are skipped and reported (D26). Card layout: D27.
Everything shown comes from Wiktionary; nothing is generated.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from html import escape

from anki_flashcard_maker.normalize import strip_stress
from anki_flashcard_maker.pipeline import LemmaEntry, Occurrence
from anki_flashcard_maker.stopwords import is_stopword
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB
from anki_flashcard_maker.wiktionary.models import Entry, Example, PresentForms

# D29: Wiktionary usage examples of this many words (tokens containing a letter).
EXAMPLE_MIN_WORDS = 5
EXAMPLE_MAX_WORDS = 12

POS_BADGES = {"verb": "v", "noun": "n", "adj": "adj", "adv": "adv"}
_AFFIX_POS = frozenset({"prefix", "suffix", "interfix", "infix", "circumfix"})

FIELDS = (
    "Lemma",
    "PosBadge",
    "AspectPair",
    "PresentForms",
    "Example",
    "ExampleTranslation",
    "Answer",
    "Etymology",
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
    # Common in the ancestor chain (D28).
    "zle-mru": "Middle Russian",
    "gem-pro": "Proto-Germanic",
    "trk-pro": "Proto-Turkic",
    "la-lat": "Late Latin",
    "la-med": "Medieval Latin",
    "la-new": "New Latin",
    "gkm": "Byzantine Greek",
    "el": "Greek",
    "gmh": "Middle High German",
    "goh": "Old High German",
    "fro": "Old French",
    "es": "Spanish",
    "ar": "Arabic",
    "fa": "Persian",
    "ota": "Ottoman Turkish",
    "he": "Hebrew",
    "hbo": "Biblical Hebrew",
    "hy": "Armenian",
    "ka": "Georgian",
    "sa": "Sanskrit",
    "ja": "Japanese",
    "ko": "Korean",
    "cmn": "Mandarin",
    "kk": "Kazakh",
    "mul": "Translingual",
}


@dataclass(slots=True)
class NoteData:
    """One note: a lemma, its Wiktionary entries, where it was seen, and the data that
    needed further lookups (resolved in `build_notes` so rendering stays pure)."""

    lemma: str
    entries: tuple[Entry, ...]
    occurrences: list[Occurrence] = field(default_factory=list)
    ambiguous: bool = False
    # я / ты / они of the imperfective: the lemma's own, or its imperfective partner's.
    present_forms: PresentForms | None = None
    # Each etymology part (на-, ходи́ть) → its glosses (with qualifiers) from the DB.
    part_glosses: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(slots=True)
class _Pending:
    occurrences: list[Occurrence]
    ambiguous: bool


def _first_verb(entries: Iterable[Entry]) -> Entry | None:
    return next((e for e in entries if e.pos == "verb"), None)


def _imperfective_present(entries: tuple[Entry, ...], db: WiktionaryDB) -> PresentForms | None:
    verb = _first_verb(entries)
    if verb is None:
        return None
    if verb.aspect != "pf":
        return verb.present_forms
    for partner in verb.aspect_partners:
        if partner.relation != "imperfective":
            continue
        candidates = [e for e in db.lookup(partner.partner) if e.pos == "verb"]
        exact = [e for e in candidates if e.stressed == partner.partner]
        for e in exact or candidates:
            if e.present_forms:
                return e.present_forms
    return None


def _part_glosses(entries: tuple[Entry, ...], db: WiktionaryDB) -> dict[str, tuple[str, ...]]:
    """Glosses for each etymology part. A hyphenated part (на-, -ость) prefers prefix and
    suffix entries over a same-spelled word; a part with no entry gets no glosses."""
    found: dict[str, tuple[str, ...]] = {}
    for part in (p for e in entries for p in e.components):
        if part in found:
            continue
        candidates = db.lookup(part)
        if part.startswith("-") or part.endswith("-"):
            candidates = [e for e in candidates if e.pos in _AFFIX_POS] or candidates
        found[part] = (candidates[0].raw_glosses or candidates[0].glosses) if candidates else ()
    return found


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
        entries = tuple(db.lookup(lemma))
        if not entries:
            skipped.append(lemma)
            continue
        notes.append(
            NoteData(
                lemma,
                entries,
                p.occurrences,
                p.ambiguous,
                present_forms=_imperfective_present(entries, db),
                part_glosses=_part_glosses(entries, db),
            )
        )
    return notes, skipped


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code, code)


def headword(entries: Iterable[Entry]) -> str:
    """Distinct stressed forms joined by " / ". An unmarked form (стать, a monosyllable)
    is left out when a marked form of the same word (ста́ть) is already there."""
    forms = list(dict.fromkeys(e.stressed for e in entries))
    marked = {strip_stress(f) for f in forms if strip_stress(f) != f}
    return " / ".join(f for f in forms if f != strip_stress(f) or f not in marked)


def _pos_badges(entries: Iterable[Entry]) -> str:
    badges = dict.fromkeys(POS_BADGES[e.pos] for e in entries if e.pos in POS_BADGES)
    return "".join(f'<span class="pos">{b}</span>' for b in badges)


def _labelled(forms: Iterable[str], label: str) -> str:
    words = ", ".join(escape(f) for f in forms)
    return f'<span class="asp-word">{words}</span> <span class="asp">{label}</span>'


def _aspect_pair(entries: Iterable[Entry]) -> str:
    """Both aspects, imperfective first: находи́ть impf · найти́ pf."""
    verb = _first_verb(entries)
    if verb is None or verb.aspect is None:
        return ""
    if verb.aspect == "biaspectual":
        return _labelled([verb.stressed], "impf/pf")
    own = [verb.stressed]
    impf = (
        own
        if verb.aspect == "impf"
        else [p.partner for p in verb.aspect_partners if p.relation == "imperfective"]
    )
    pf = (
        own
        if verb.aspect == "pf"
        else [p.partner for p in verb.aspect_partners if p.relation == "perfective"]
    )
    parts = [_labelled(impf, "impf")] if impf else []
    if pf:
        parts.append(_labelled(pf, "pf"))
    return ' <span class="sep">·</span> '.join(parts)


def _present(forms: PresentForms | None) -> str:
    if forms is None:
        return ""
    slots = (("я", forms.first_sg), ("ты", forms.second_sg), ("они", forms.third_pl))
    return "".join(
        f'<span class="pres"><span class="pron">{pron}</span> {escape(form)}</span>'
        for pron, form in slots
        if form
    )


def word_count(text: str) -> int:
    """Words in a sentence: whitespace-separated tokens that contain a letter."""
    return sum(1 for token in text.split() if any(c.isalpha() for c in token))


def choose_example(entries: Iterable[Entry]) -> Example | None:
    """The first Wiktionary example of 5–12 words, in entry then sense order (D29)."""
    return next(
        (
            x
            for e in entries
            for x in e.examples
            if EXAMPLE_MIN_WORDS <= word_count(x.text) <= EXAMPLE_MAX_WORDS
        ),
        None,
    )


_LEADING_QUALIFIER = re.compile(r"^\([^)]*\)\s*")
_ANSWER_CUT = re.compile(r":| \(|,")


def shorten_gloss(gloss: str) -> str:
    """A gloss cut down for the answer (D27): a leading bracketed qualifier removed, then
    everything from the first ":", " (" or "," dropped, then trimmed. If nothing is left, the
    original gloss is kept. A leading "to " is removed either way."""
    short = _ANSWER_CUT.split(_LEADING_QUALIFIER.sub("", gloss), maxsplit=1)[0].strip()
    return (short or gloss).removeprefix("to ")


def short_answer(entries: Iterable[Entry]) -> str:
    """First gloss of each entry, shortened, joined by " / " (castle / lock)."""
    firsts = (shorten_gloss(e.glosses[0]) for e in entries if e.glosses)
    return " / ".join(dict.fromkeys(firsts))


def _list(items: Iterable[str]) -> str:
    lis = "".join(f"<li>{escape(i)}</li>" for i in items)
    return f"<ul>{lis}</ul>" if lis else ""


def _parts(entry: Entry, part_glosses: dict[str, tuple[str, ...]]) -> str:
    return "".join(
        f'<div class="part"><div class="part-head">{escape(part)}</div>'
        f"{_list(part_glosses.get(part, ()))}</div>"
        for part in entry.components
    )


def _chain(entry: Entry) -> str:
    return "".join(
        f' <span class="arrow">←</span> {escape(lang_name(link.lang))} <i>{escape(link.term)}</i>'
        for link in entry.chain
    ).strip()


def _cognates(entry: Entry) -> str:
    parts = []
    for c in entry.cognates:
        text = f"{escape(lang_name(c.lang))} <i>{escape(c.alt or c.term)}</i>"
        if c.transliteration:
            text += f" ({escape(c.transliteration)})"
        if c.gloss:
            text += f" “{escape(c.gloss)}”"
        parts.append(text)
    return ", ".join(parts)


def _origin(entry: Entry, part_glosses: dict[str, tuple[str, ...]]) -> str:
    """Parts if Wiktionary's templates build the word from parts, else the ancestor
    chain; then cognates. Empty if Wiktionary gives none of these."""
    if entry.components:
        html = f'<div class="parts">{_parts(entry, part_glosses)}</div>'
    elif entry.chain:
        html = f'<div class="chain">{_chain(entry)}</div>'
    else:
        html = ""
    if entry.cognates:
        html += f'<div class="cognates">Cognates: {_cognates(entry)}</div>'
    return html


def _etymology(note: NoteData) -> str:
    """Body of the back's collapsed Etymology section: each entry's meanings, then its
    origin; an origin identical to the previous entry's is shown once (знать)."""
    blocks: list[str] = []
    previous = ""
    any_origin = False
    many = len(note.entries) > 1
    for e in note.entries:
        pos = f' <span class="ety-pos">{escape(e.pos)}</span>' if many else ""
        meanings = _list(e.raw_glosses or e.glosses)
        block = f'<div class="ety-head">{escape(e.stressed)}{pos}</div>{meanings}'
        origin = _origin(e, note.part_glosses)
        if origin and origin != previous:
            block += origin
        previous = origin or previous
        any_origin = any_origin or bool(origin)
        blocks.append(f'<div class="ety-entry">{block}</div>')
    if not any_origin:
        blocks.append('<div class="unknown">Etymology unknown</div>')
    return "".join(blocks)


def render_fields(note: NoteData) -> dict[str, str]:
    """HTML for each field in `FIELDS`; empty string where there is no data."""
    entries = note.entries
    example = choose_example(entries)
    return {
        "Lemma": escape(headword(entries)),
        "PosBadge": _pos_badges(entries),
        "AspectPair": _aspect_pair(entries),
        "PresentForms": _present(note.present_forms),
        "Example": escape(example.text) if example else "",
        "ExampleTranslation": escape(example.translation) if example else "",
        "Answer": escape(short_answer(entries)),
        "Etymology": _etymology(note),
    }
