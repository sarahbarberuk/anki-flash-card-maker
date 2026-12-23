"""Stream a kaikki.org JSONL dump into SQLite.

The dump is untrusted data: it is only ever parsed with `json`, never evaluated.
`parse_entry` is pure so the parsing rules can be tested without a database.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from importlib import resources
from pathlib import Path
from typing import Any, cast

from anki_flashcard_maker.normalize import lookup_key
from anki_flashcard_maker.wiktionary.models import (
    Ancestor,
    Aspect,
    AspectPartner,
    ChainLink,
    Cognate,
    Entry,
    Example,
    PieForm,
    PresentForms,
    Relation,
)

COGNATE_LANGS = frozenset({"en", "fr", "de"})
PIE = "ine-pro"
_PARTNER_EXTRA_TAGS = frozenset({"suppletive", "semelfactive"})
_NOT_SELF_INFINITIVE = frozenset({"dated", "obsolete"})
_BATCH = 5000

type Json = dict[str, Any]


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


_TREE_MARKER = "Etymology tree"
_OPENERS = (
    "Inherited|Borrowed|From|Learned|Derived|Univerbation|Ultimately|Calque|Compound|Blend"
    "|Unknown|Uncertain|Perhaps|Possibly|Probably|Originally|First|Cognate|Doublet|Reborrowed"
    "|Semi-learned|Coined|Back-formation|Clipping|Abbreviation|Onomatopoeic"
)
_PROSE_START = re.compile(rf"^({_OPENERS})\b")
_PROSE_INSIDE = re.compile(rf"\s({_OPENERS})\b")


def strip_etymology_tree(text: str) -> str:
    """Remove the "Etymology tree" diagram that the Wiktionary page UI leaves in
    `etymology_text` (docs/decisions.md D18). Nothing else is touched.

    The diagram starts at a line that is exactly "Etymology tree" and ends at the last
    "Russian <word>" line before the first prose line. If no such end is found the
    text is returned unchanged rather than cutting at a guess.
    """
    lines = text.split("\n")
    if _TREE_MARKER not in lines:
        return text
    start = lines.index(_TREE_MARKER)
    prose = next(
        (
            i
            for i in range(start + 1, len(lines))
            if len(lines[i].split()) >= 7 or _PROSE_START.match(lines[i])
        ),
        len(lines),
    )
    # A diagram's last line is "Russian <word>"; if prose is glued on, it is not a clean end.
    ends = [
        i
        for i in range(start + 1, prose)
        if lines[i].startswith("Russian ") and not _PROSE_INSIDE.search(lines[i])
    ]
    if not ends:
        return text
    return "\n".join(lines[:start] + lines[ends[-1] + 1 :]).strip()


def _etymology_number(value: object) -> int | None:
    """kaikki writes this as a string ("1"); accept an int too."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return None


def _dicts(value: object) -> list[Json]:
    if not isinstance(value, list):
        return []
    return [cast(Json, item) for item in value if isinstance(item, dict)]


def _tags(item: Json) -> frozenset[str]:
    raw = item.get("tags")
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(tag for tag in raw if isinstance(tag, str))


def _own_form(forms: list[Json], word: str) -> tuple[str, frozenset[str]]:
    """The headword with Wiktionary's stress mark, and the tags on that form.

    Prefers the `canonical` form. Some entries (e.g. the verb стать) have none, so
    fall back to the current infinitive of the same word. Never guesses a stress.
    """
    for form in forms:
        text = _text(form.get("form"))
        if text and "canonical" in _tags(form):
            return text, _tags(form)
    for form in forms:
        text = _text(form.get("form"))
        tags = _tags(form)
        if (
            text
            and "infinitive" in tags
            and not tags & _NOT_SELF_INFINITIVE
            and lookup_key(text) == lookup_key(word)
        ):
            return text, tags
    return word, frozenset()


def _aspect(pos: str, own_tags: frozenset[str], head_templates: list[Json]) -> Aspect | None:
    if pos != "verb":
        return None
    if {"perfective", "imperfective"} <= own_tags:
        return "biaspectual"
    if "imperfective" in own_tags:
        return "impf"
    if "perfective" in own_tags:
        return "pf"
    for head in head_templates:
        expansion = _text(head.get("expansion")) or ""
        if re.search(r"\b(impf or pf|pf or impf)\b", expansion):
            return "biaspectual"
        if re.search(r"\bimpf\b", expansion):
            return "impf"
        if re.search(r"\bpf\b", expansion):
            return "pf"
    return None


def _partners(forms: list[Json], word: str) -> tuple[AspectPartner, ...]:
    partners: dict[tuple[str, Relation], AspectPartner] = {}
    for form in forms:
        text = _text(form.get("form"))
        tags = _tags(form)
        if not text or lookup_key(text) == lookup_key(word):
            continue
        relation: Relation
        if tags - _PARTNER_EXTRA_TAGS == {"perfective"}:
            relation = "perfective"
        elif tags - _PARTNER_EXTRA_TAGS == {"imperfective"}:
            relation = "imperfective"
        else:
            continue
        partners.setdefault((text, relation), AspectPartner(text, relation))
    return tuple(partners.values())


def _last_text(value: object) -> str | None:
    """The last item of a list of strings; a sub-sense lists [parent, child]."""
    return _text(value[-1]) if isinstance(value, list) and value else None


def _glosses(senses: list[Json]) -> dict[str, str]:
    """Every gloss (D28), skipping form-of senses, mapped to the same gloss with
    Wiktionary's qualifier from `raw_glosses` ("(figuratively) to think"), if any."""
    glosses: dict[str, str] = {}
    for sense in senses:
        if "form-of" in _tags(sense):
            continue
        gloss = _last_text(sense.get("glosses"))
        if gloss and gloss not in glosses:
            raw = _last_text(sense.get("raw_glosses"))
            glosses[gloss] = (raw.removesuffix(":").strip() or gloss) if raw else gloss
    return glosses


_PRESENT_SLOTS = {
    "first_sg": frozenset({"first-person", "present", "singular"}),
    "second_sg": frozenset({"second-person", "present", "singular"}),
    "third_pl": frozenset({"third-person", "present", "plural"}),
}


def _present_forms(forms: list[Json]) -> PresentForms | None:
    """я / ты / они present forms: the first form whose tags are exactly that
    person, number and present tense. Perfective verbs have none (theirs are `future`)."""
    found: dict[str, str] = {}
    for form in forms:
        text = _text(form.get("form"))
        tags = _tags(form)
        for slot, wanted in _PRESENT_SLOTS.items():
            if text and text != "-" and tags == wanted:
                found.setdefault(slot, text)
    if not found:
        return None
    return PresentForms(found.get("first_sg"), found.get("second_sg"), found.get("third_pl"))


_PART_TEMPLATES = frozenset(
    {"af", "affix", "prefix", "pre", "suffix", "suf", "compound", "com", "confix", "con", "surf"}
)


def _positional(args: Json) -> list[str]:
    """Arguments 2, 3, ... up to the first missing one, inline modifiers (<t:...>) cut."""
    values: list[str] = []
    position = 2
    while (value := args.get(str(position))) is not None:
        values.append(value.split("<", 1)[0].strip() if isinstance(value, str) else "")
        position += 1
    return values


def _components(templates: list[Json]) -> tuple[str, ...]:
    """The parts of the first affix/compound template from `ru` (D28), as Wiktionary
    writes them. Old-style {{prefix}}/{{suffix}}/{{confix}} omit the hyphen, so it
    is added where the template's own name says which part is the affix."""
    for template in templates:
        name = template.get("name")
        args = template.get("args")
        if name not in _PART_TEMPLATES or not isinstance(args, dict) or args.get("1") != "ru":
            continue
        parts = _positional(args)
        if name in {"prefix", "pre", "confix", "con"} and parts and parts[0]:
            parts[0] = parts[0] if parts[0].endswith("-") else parts[0] + "-"
        if name in {"suffix", "suf"}:
            parts = [parts[0]] + [p if not p or p.startswith("-") else "-" + p for p in parts[1:]]
        if name in {"confix", "con"} and len(parts) > 1 and parts[-1]:
            parts[-1] = parts[-1] if parts[-1].startswith("-") else "-" + parts[-1]
        kept = tuple(p for p in parts if p and p != "-" and ":" not in p)
        if len(kept) >= 2:
            return kept
    return ()


def _examples(senses: list[Json]) -> tuple[Example, ...]:
    """Short usage examples (`type` "example", not quotations) that have an English
    translation, verbatim, in sense order (D28). Length is filtered when rendering."""
    found: dict[str, Example] = {}
    for sense in senses:
        if "form-of" in _tags(sense):
            continue
        for example in _dicts(sense.get("examples")):
            text = _text(example.get("text"))
            translation = _text(example.get("translation")) or _text(example.get("english"))
            if example.get("type") == "example" and text and translation:
                found.setdefault(text, Example(text, translation))
    return tuple(found.values())


def _pronunciations(sounds: list[Json]) -> tuple[str, ...]:
    """IPA from `sounds`, verbatim, in listed order (D37). An item with a tag or a note
    (dated, regional, proscribed, casual speech) is skipped."""
    found = (_text(s.get("ipa")) for s in sounds if not _tags(s) and _text(s.get("note")) is None)
    return tuple(dict.fromkeys(ipa for ipa in found if ipa))


def _cognates(templates: list[Json]) -> tuple[Cognate, ...]:
    """English, French and German `cog` templates, exactly as Wiktionary lists them.

    Language codes must match exactly: Old English (ang) or Middle High German (gmh)
    are not English or German here. Nothing is inferred.
    """
    found: dict[tuple[str, str], Cognate] = {}
    for template in templates:
        args = template.get("args")
        if template.get("name") != "cog" or not isinstance(args, dict):
            continue
        lang = _text(args.get("1"))
        term = _text(args.get("2"))
        if lang not in COGNATE_LANGS or not term or term == "-":
            continue
        found.setdefault(
            (lang, term),
            Cognate(
                lang=lang,
                term=term,
                alt=_text(args.get("3")),
                transliteration=_text(args.get("tr")),
                gloss=_text(args.get("4")) or _text(args.get("t")) or _text(args.get("gloss")),
            ),
        )
    return tuple(found.values())


_CHAIN_TEMPLATES = frozenset({"inh", "inh+", "der", "bor", "bor+"})
# Older stages rank higher; any other language (e.g. German for a loanword) ranks 1.
_AGE_RANK = {
    PIE: 5,
    "ine-bsl-pro": 4,
    "ine-sla-pro": 4,
    "sla-pro": 3,
    "orv": 2,
    "cu": 2,
    "zle-ort": 2,
}


def _pie_forms(templates: list[Json]) -> tuple[PieForm, ...]:
    """Proto-Indo-European forms, only as Wiktionary states them.

    - `root`: {{root|ru|ine-pro|*h₁ey-}} (several roots may follow in args 3, 4, ...).
    - `chain`: the ine-pro term of an inh/der template, e.g. *ǵnéh₃t for знать.
    """
    forms: dict[tuple[str, str], PieForm] = {}
    for template in templates:
        args = template.get("args")
        name = template.get("name")
        if not isinstance(args, dict) or args.get("1") != "ru":
            continue
        if name == "root" and args.get("2") == PIE:
            position = 3
            while (value := args.get(str(position))) is not None:
                if root := _text(value):
                    forms.setdefault((root, "root"), PieForm(root, "root"))
                position += 1
        elif name in _CHAIN_TEMPLATES and args.get("2") == PIE and (term := _text(args.get("3"))):
            forms.setdefault((term, "chain"), PieForm(term, "chain"))
    return tuple(forms.values())


def _chain(templates: list[Json]) -> tuple[ChainLink, ...]:
    """The inh/der/bor chain from `ru` in listed order, first term per language only
    (drops repeats such as inh+ and side notes such as идти's *šьdlъ) (D28)."""
    links: dict[str, ChainLink] = {}
    for template in templates:
        args = template.get("args")
        if template.get("name") not in _CHAIN_TEMPLATES or not isinstance(args, dict):
            continue
        lang = _text(args.get("2"))
        term = _text(args.get("3"))
        if args.get("1") == "ru" and lang and term and term != "-":
            links.setdefault(lang, ChainLink(lang, term))
    return tuple(links.values())


def _ancestor(templates: list[Json]) -> Ancestor | None:
    """The oldest ancestor named in the chain: highest age rank, first listed on a tie."""
    best: Ancestor | None = None
    best_rank = 0
    for template in templates:
        args = template.get("args")
        if template.get("name") not in _CHAIN_TEMPLATES or not isinstance(args, dict):
            continue
        lang = _text(args.get("2"))
        term = _text(args.get("3"))
        if args.get("1") != "ru" or not lang or not term or term == "-":
            continue
        rank = _AGE_RANK.get(lang, 1)
        if rank > best_rank:
            best, best_rank = Ancestor(lang, term), rank
    return best


def parse_entry(raw: Json) -> Entry | None:
    """Turn one kaikki line into an Entry, or None if it is not a usable Russian entry
    (another language, or only form-of senses such as стали → сталь)."""
    word = _text(raw.get("word"))
    pos = _text(raw.get("pos"))
    if raw.get("lang_code") != "ru" or not word or not pos:
        return None
    senses = _dicts(raw.get("senses"))
    glosses = _glosses(senses)
    if not glosses:
        return None
    forms = _dicts(raw.get("forms"))
    stressed, own_tags = _own_form(forms, word)
    raw_text = _text(raw.get("etymology_text"))
    etymology_text = _text(strip_etymology_tree(raw_text)) if raw_text else None
    # Structured etymology only where Wiktionary also gives etymology_text.
    templates = _dicts(raw.get("etymology_templates")) if etymology_text else []
    return Entry(
        word=word,
        stressed=stressed,
        pos=pos,
        etymology_number=_etymology_number(raw.get("etymology_number")),
        etymology_text=etymology_text,
        aspect=_aspect(pos, own_tags, _dicts(raw.get("head_templates"))),
        glosses=tuple(glosses),
        aspect_partners=_partners(forms, word) if pos == "verb" else (),
        cognates=_cognates(templates),
        pie_forms=_pie_forms(templates),
        ancestor=_ancestor(templates),
        raw_glosses=tuple(glosses.values()),
        present_forms=_present_forms(forms) if pos == "verb" else None,
        components=_components(templates),
        chain=_chain(templates),
        examples=_examples(senses),
        ipa=_pronunciations(_dicts(raw.get("sounds"))),
    )


def iter_entries(jsonl: Path) -> Iterator[Entry]:
    """Stream usable entries from a kaikki JSONL file, one line at a time."""
    with jsonl.open(encoding="utf-8") as lines:
        for line in lines:
            if not line.strip():
                continue
            raw = json.loads(line)
            if isinstance(raw, dict):
                entry = parse_entry(cast(Json, raw))
                if entry is not None:
                    yield entry


def schema_sql() -> str:
    return (
        resources.files("anki_flashcard_maker.wiktionary")
        .joinpath("schema.sql")
        .read_text(encoding="utf-8")
    )


def _insert(con: sqlite3.Connection, first_id: int, batch: list[Entry]) -> None:
    for offset, entry in enumerate(batch):
        entry_id = first_id + offset
        con.execute(
            "INSERT INTO entry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entry_id,
                entry.word,
                lookup_key(entry.word),
                entry.stressed,
                entry.pos,
                entry.etymology_number,
                entry.etymology_text,
                entry.aspect,
                entry.ancestor.lang if entry.ancestor else None,
                entry.ancestor.term if entry.ancestor else None,
            ),
        )
        con.executemany(
            "INSERT INTO sense VALUES (?, ?, ?, ?)",
            [
                (entry_id, i, g, r)
                for i, (g, r) in enumerate(zip(entry.glosses, entry.raw_glosses, strict=True))
            ],
        )
        con.executemany(
            "INSERT INTO aspect_partner VALUES (?, ?, ?, ?)",
            [(entry_id, i, p.partner, p.relation) for i, p in enumerate(entry.aspect_partners)],
        )
        con.executemany(
            "INSERT INTO etymology_cognate VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (entry_id, i, c.lang, c.term, c.alt, c.transliteration, c.gloss)
                for i, c in enumerate(entry.cognates)
            ],
        )
        con.executemany(
            "INSERT INTO pie_form VALUES (?, ?, ?, ?)",
            [(entry_id, i, f.form, f.kind) for i, f in enumerate(entry.pie_forms)],
        )
        if p := entry.present_forms:
            con.execute(
                "INSERT INTO present_forms VALUES (?, ?, ?, ?)",
                (entry_id, p.first_sg, p.second_sg, p.third_pl),
            )
        con.executemany(
            "INSERT INTO etymology_component VALUES (?, ?, ?)",
            [(entry_id, i, part) for i, part in enumerate(entry.components)],
        )
        con.executemany(
            "INSERT INTO etymology_chain VALUES (?, ?, ?, ?)",
            [(entry_id, i, link.lang, link.term) for i, link in enumerate(entry.chain)],
        )
        con.executemany(
            "INSERT INTO example VALUES (?, ?, ?, ?)",
            [(entry_id, i, x.text, x.translation) for i, x in enumerate(entry.examples)],
        )
        con.executemany(
            "INSERT INTO pronunciation VALUES (?, ?, ?)",
            [(entry_id, i, ipa) for i, ipa in enumerate(entry.ipa)],
        )


def build_db(jsonl: Path, out: Path) -> int:
    """Build a fresh database at `out` from `jsonl`; returns the number of entries.

    Written to a temporary file in one transaction, then moved into place, so a
    failed build never replaces a good database.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    try:
        con.executescript(schema_sql())
        count = 0
        batch: list[Entry] = []
        for entry in iter_entries(jsonl):
            batch.append(entry)
            if len(batch) == _BATCH:
                _insert(con, count + 1, batch)
                count += len(batch)
                batch = []
        _insert(con, count + 1, batch)
        count += len(batch)
        con.commit()
    except BaseException:
        con.close()
        tmp.unlink(missing_ok=True)
        raise
    con.close()
    tmp.replace(out)
    return count
