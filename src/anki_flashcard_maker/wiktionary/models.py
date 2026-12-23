"""Plain data records shared by the loader and the lookup."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Aspect = Literal["impf", "pf", "biaspectual"]
Relation = Literal["perfective", "imperfective"]


@dataclass(frozen=True, slots=True)
class AspectPartner:
    partner: str  # stressed, as Wiktionary gives it
    relation: Relation


@dataclass(frozen=True, slots=True)
class Cognate:
    """A cognate from a Wiktionary `cog` template (docs/decisions.md D15)."""

    lang: str  # "en", "fr" or "de"
    term: str
    alt: str | None = None
    transliteration: str | None = None
    gloss: str | None = None


@dataclass(frozen=True, slots=True)
class PieForm:
    """A Proto-Indo-European form: a `root` template, or the `ine-pro` term in the
    inherited/derived chain (docs/decisions.md D15)."""

    form: str
    kind: Literal["root", "chain"]


@dataclass(frozen=True, slots=True)
class Ancestor:
    """The oldest ancestor in the etymology chain, with its Wiktionary language code."""

    lang: str  # e.g. "ine-pro", "sla-pro", "orv", "de"
    term: str


@dataclass(frozen=True, slots=True)
class ChainLink:
    """One step of the inherited/derived chain from an inh/der/bor template (D28)."""

    lang: str  # Wiktionary language code
    term: str


@dataclass(frozen=True, slots=True)
class Example:
    """A Wiktionary usage example (`type` "example") with its English translation (D28)."""

    text: str
    translation: str


@dataclass(frozen=True, slots=True)
class PresentForms:
    """я / ты / они present-tense forms of a verb, stressed as Wiktionary gives them (D28)."""

    first_sg: str | None
    second_sg: str | None
    third_pl: str | None


@dataclass(frozen=True, slots=True)
class Entry:
    """One Wiktionary entry: a word + part of speech + etymology."""

    word: str
    stressed: str
    pos: str
    etymology_number: int | None
    etymology_text: str | None
    aspect: Aspect | None
    glosses: tuple[str, ...]
    aspect_partners: tuple[AspectPartner, ...] = ()
    cognates: tuple[Cognate, ...] = ()
    pie_forms: tuple[PieForm, ...] = ()
    ancestor: Ancestor | None = None
    # Each sense's gloss with Wiktionary's qualifier, e.g. "(figuratively) to think";
    # same length and order as `glosses`.
    raw_glosses: tuple[str, ...] = ()
    present_forms: PresentForms | None = None
    components: tuple[str, ...] = ()  # affix/compound parts, e.g. ("на-", "ходи́ть")
    chain: tuple[ChainLink, ...] = ()
    examples: tuple[Example, ...] = ()
    ipa: tuple[str, ...] = ()  # standard pronunciations, e.g. ("[zɐˈmok]",) (D37)
