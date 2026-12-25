"""Resolved occurrences + Wiktionary entries → note data and HTML card fields.

Each occurrence arrives with its lemma already chosen (resolution.py, docs/decisions.md D32);
the stopword and name filters run again on that choice. Lemmas with no Wiktionary entry are
skipped and reported (D26). Card layout: D27, note type: D35.
Every field comes from Wiktionary except the example sentence and its translation, which
are AI-written (D33) and attached to the note by the caller.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from html import escape

from anki_flashcard_maker.normalize import strip_stress
from anki_flashcard_maker.pipeline import Occurrence
from anki_flashcard_maker.resolution import ResolvedOccurrence
from anki_flashcard_maker.stopwords import is_stopword
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB
from anki_flashcard_maker.wiktionary.models import Entry, PresentForms

# Example sentences of this many words (tokens containing a letter); D29, kept by D33.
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
    # D35: "ai" when the note has an example (all examples are AI-written, D33); not shown.
    "ExampleSource",
    # D38, D42: <audio> or [sound:…] tags, or empty when there is no audio. WordAudio has the
    # headword's; the other form of a verb has its own in AspectPair (D60).
    "WordAudio",
    "SentenceAudio",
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


@dataclass(frozen=True, slots=True)
class CardExample:
    """An AI-written example sentence (no stress marks) and its English translation (D33)."""

    ru: str
    en: str


@dataclass(slots=True)
class NoteData:
    """One note: a lemma, its Wiktionary entries, where it was seen, and the data that
    needed further lookups (resolved in `build_notes` so rendering stays pure)."""

    lemma: str
    entries: tuple[Entry, ...]
    occurrences: list[Occurrence] = field(default_factory=list)
    # Some occurrence fell back to pymorphy3's top reading (D24, D32).
    ambiguous: bool = False
    # Some occurrence's lemma was chosen by the AI (D32).
    ai_resolved: bool = False
    # я / ты / они of the imperfective: the lemma's own, or its imperfective partner's.
    present_forms: PresentForms | None = None
    # Each etymology part (на-, ходи́ть) → its glosses (with qualifiers) from the DB.
    part_glosses: dict[str, tuple[str, ...]] = field(default_factory=dict)
    example: CardExample | None = None
    # Each spoken form (the word, and a verb's aspect partner) → Wiktionary's IPA for it (D37).
    pronunciations: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # MP3 file names, set by the audio step (D38). Words: each spoken form → its file.
    word_audio: dict[str, str] = field(default_factory=dict)
    sentence_audio: str | None = None


@dataclass(slots=True)
class _Pending:
    occurrences: list[Occurrence] = field(default_factory=list)
    ambiguous: bool = False
    ai_resolved: bool = False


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


def _pronunciations(entries: tuple[Entry, ...], db: WiktionaryDB) -> dict[str, tuple[str, ...]]:
    """Wiktionary's IPA for each spoken form, from the entries with that same stressed form."""
    found: dict[str, tuple[str, ...]] = {}
    for form in spoken_forms(entries):
        same = [e for e in entries if e.stressed == form] or [
            e for e in db.lookup(form) if e.stressed == form
        ]
        found[form] = tuple(dict.fromkeys(ipa for e in same for ipa in e.ipa))
    return found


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
    resolved: Iterable[ResolvedOccurrence],
    db: WiktionaryDB,
    *,
    keep_stopwords: bool = False,
    keep_names: bool = False,
) -> tuple[list[NoteData], list[str]]:
    """Return notes in order of first appearance, and the lemmas with no Wiktionary entry.

    The stopword and name filters are applied again to each chosen lemma (D32), since the
    lemmas command only drops a word when all of its options are stopwords or its top
    reading is a name.
    """
    pending: dict[str, _Pending] = {}
    for r in resolved:
        if not keep_stopwords and is_stopword(r.lemma):
            continue
        if not keep_names and r.option.is_name:
            continue
        p = pending.setdefault(r.lemma, _Pending())
        p.occurrences.append(r.occurrence)
        p.ambiguous = p.ambiguous or r.how == "top"
        p.ai_resolved = p.ai_resolved or r.how == "ai"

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
                p.ai_resolved,
                present_forms=_imperfective_present(entries, db),
                part_glosses=_part_glosses(entries, db),
                pronunciations=_pronunciations(entries, db),
            )
        )
    return notes, skipped


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code, code)


def _headword_forms(entries: Iterable[Entry]) -> list[str]:
    """Distinct stressed forms. An unmarked form (стать, a monosyllable)
    is left out when a marked form of the same word (ста́ть) is already there."""
    forms = list(dict.fromkeys(e.stressed for e in entries))
    marked = {strip_stress(f) for f in forms if strip_stress(f) != f}
    return [f for f in forms if f != strip_stress(f) or f not in marked]


def headword(entries: Iterable[Entry]) -> str:
    return " / ".join(_headword_forms(entries))


def _pos_badges(entries: Iterable[Entry]) -> str:
    badges = dict.fromkeys(POS_BADGES[e.pos] for e in entries if e.pos in POS_BADGES)
    return "".join(f'<span class="pos">{b}</span>' for b in badges)


def _labelled(forms: Iterable[str], label: str, buttons: dict[str, str]) -> str:
    words = ", ".join(_with_button(f, buttons) for f in forms)
    return f'<span class="asp-word">{words}</span> <span class="asp">{label}</span>'


def _aspect_forms(verb: Entry) -> tuple[list[str], list[str]]:
    """The imperfective and the perfective forms of a verb and its aspect partners."""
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
    return impf, pf


def spoken_forms(entries: tuple[Entry, ...]) -> list[str]:
    """The forms to say, in card order (D38): for a verb the first imperfective, then the
    first perfective; then every headword form not said yet (за́мок, замо́к)."""
    forms: list[str] = []
    verb = _first_verb(entries)
    if verb is not None and verb.aspect in ("impf", "pf"):
        impf, pf = _aspect_forms(verb)
        forms = [*impf[:1], *pf[:1]]
    return list(dict.fromkeys([*forms, *_headword_forms(entries)]))


def _aspect_pair(entries: Iterable[Entry], buttons: dict[str, str]) -> str:
    """Both aspects, imperfective first: находи́ть impf · найти́ pf. `buttons` has the audio of
    the forms that are not in the headword, which already has its own (D60)."""
    verb = _first_verb(entries)
    if verb is None or verb.aspect is None:
        return ""
    if verb.aspect == "biaspectual":
        return _labelled([verb.stressed], "impf/pf", buttons)
    impf, pf = _aspect_forms(verb)
    parts = [_labelled(impf, "impf", buttons)] if impf else []
    if pf:
        parts.append(_labelled(pf, "pf", buttons))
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


def _audio_html(file_name: str, *, autoplay: bool) -> str:
    """One clip (D42). Anki plays [sound:…] by itself; an <audio> tag waits for a click. Both
    are media references to Anki, as long as the whole tag is in the field."""
    if autoplay:
        return f"[sound:{file_name}]"
    return f'<audio src="{file_name}" controls preload="none"></audio>'


def _with_button(form: str, buttons: dict[str, str]) -> str:
    if form not in buttons:
        return escape(form)
    return f'<span class="said">{escape(form)}<span class="audio">{buttons[form]}</span></span>'


def _headword_audio(forms: list[str], buttons: dict[str, str]) -> str:
    """The clip of a single headword, which the template puts after it. If there are several
    (за́мок / замо́к), they are repeated here, each with its own button, and the template's script
    takes away the plain ones (D60)."""
    if not any(form in buttons for form in forms):
        return ""
    if len(forms) == 1:
        return buttons[forms[0]]
    return f'<span class="each">{" / ".join(_with_button(f, buttons) for f in forms)}</span>'


def render_fields(note: NoteData, *, autoplay: bool = False) -> dict[str, str]:
    """HTML for each field in `FIELDS`; empty string where there is no data."""
    entries = note.entries
    example = note.example
    headwords = _headword_forms(entries)
    buttons = {f: _audio_html(name, autoplay=autoplay) for f, name in note.word_audio.items()}
    others = {form: html for form, html in buttons.items() if form not in headwords}
    return {
        "Lemma": escape(headword(entries)),
        "PosBadge": _pos_badges(entries),
        "AspectPair": _aspect_pair(entries, others),
        "PresentForms": _present(note.present_forms),
        "Example": escape(example.ru) if example else "",
        "ExampleTranslation": escape(example.en) if example else "",
        "Answer": escape(short_answer(entries)),
        "Etymology": _etymology(note),
        "ExampleSource": "ai" if example else "",
        "WordAudio": _headword_audio(headwords, buttons),
        "SentenceAudio": (
            _audio_html(note.sentence_audio, autoplay=autoplay) if note.sentence_audio else ""
        ),
    }
