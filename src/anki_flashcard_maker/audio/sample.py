"""`ankimaker audio-sample`: the same words read three ways, to judge a voice by ear (D36).

- plain: the bare spelling, so the voice chooses the stress;
- mark: the spelling with Wiktionary's stress mark (U+0301) left in the text;
- ipa: Wiktionary's IPA in a <phoneme> tag.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from anki_flashcard_maker.audio.phonemes import azure_ipa
from anki_flashcard_maker.audio.ssml import Clip, phoneme_body, text_body
from anki_flashcard_maker.normalize import strip_stress
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB

SAMPLE_VOICES = ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural")
SAMPLE_TEXTS = (
    "за́мок",
    "замо́к",
    "находи́ть",
    "найти́",
    "сего́дня",
    "лёгкий",
    "На горе стоит старый за́мок.",
    "Он не может открыть замо́к.",
    "Сегодня я хочу найти хорошую книгу.",
)

Variant = Literal["plain", "mark", "ipa"]
_WORD = re.compile(r"[А-Яа-яЁё\u0301]+(?:-[А-Яа-яЁё\u0301]+)*")


@dataclass(frozen=True, slots=True)
class Sample:
    file_name: str
    text: str
    variant: Variant
    clip: Clip


def _is_marked(word: str) -> bool:
    return strip_stress(word) != word


def _ipa_for(word: str, db: WiktionaryDB) -> str | None:
    lowered = word.lower()
    for entry in db.lookup(word):
        if entry.stressed.lower() == lowered and (ipa := azure_ipa(entry.stressed, entry.ipa)):
            return ipa
    return None


def _ipa_body(text: str, db: WiktionaryDB, *, every_word: bool) -> tuple[str, list[str]]:
    """`text` with its marked words (or every word) in phoneme tags, and those with no IPA."""
    body = ""
    end = 0
    without: list[str] = []
    for match in _WORD.finditer(text):
        word = match.group()
        body += text_body(text[end : match.start()])
        end = match.end()
        ipa = _ipa_for(word, db) if every_word or _is_marked(word) else None
        if ipa is None and (every_word or _is_marked(word)):
            without.append(word)
        plain = strip_stress(word)
        body += phoneme_body(plain, ipa) if ipa else text_body(plain)
    return body + text_body(text[end:]), without


def _expand(text: str, db: WiktionaryDB) -> list[str]:
    """An unmarked single word becomes each stressed form Wiktionary has for it.
    A word with ё already shows its stress."""
    if " " in text or _is_marked(text) or "ё" in text.lower():
        return [text]
    return list(dict.fromkeys(e.stressed for e in db.lookup(text))) or [text]


def _slug(text: str) -> str:
    """The first words, the stressed vowel as a capital (зАмок), safe as a file name."""
    lowered = re.sub(r"(.)\u0301", lambda m: m.group(1).upper(), text.lower())
    return "-".join(re.findall(r"\w+", lowered)[:4]) or "text"


def plan_samples(
    texts: Iterable[str], voices: Sequence[str], db: WiktionaryDB
) -> tuple[list[Sample], list[str]]:
    """The clips to make, and the words that have no usable Wiktionary IPA."""
    samples: list[Sample] = []
    without: list[str] = []
    expanded = [form for text in texts for form in _expand(text, db)]
    for n, text in enumerate(expanded, start=1):
        plain = text_body(strip_stress(text))
        ipa, missing = _ipa_body(text, db, every_word=" " not in text)
        without.extend(missing)
        bodies: dict[Variant, str] = {"plain": plain}
        if text_body(text) != plain:
            bodies["mark"] = text_body(text)
        if ipa != plain:
            bodies["ipa"] = ipa
        for voice in voices:
            short = voice.removeprefix("ru-RU-").removesuffix("Neural")
            for variant, body in bodies.items():
                name = f"{n:02}-{_slug(text)}-{re.sub(r'[^A-Za-z0-9]+', '', short)}-{variant}.mp3"
                samples.append(Sample(name, text, variant, Clip(voice, body)))
    return samples, list(dict.fromkeys(without))
