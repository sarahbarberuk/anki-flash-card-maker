"""Wiktionary IPA → the IPA phones Azure documents for ru-RU (docs/decisions.md D36, D37).

Azure rejects the whole request (HTTP 400) if it meets a phone it does not know, and it only
places the stress correctly when every syllable is dotted. So a conversion is used only when
every phone is in Azure's table and the syllables and stress agree with the stressed spelling;
otherwise there is no result and the voice reads the plain word.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

STRESS = "ˈ"
VOWELS = frozenset("aʌəɛiɪɨɔu")
_PLAIN = frozenset({*"pbtdkgxfvszʂʐmnlrj", "t͡s", "t͡ɕ", "ɕː"})
_SOFT = frozenset(f"{c}ʲ" for c in "pbtdkgxfvszmnlr")
# learn.microsoft.com/azure/ai-services/speech-service/speech-ssml-phonetic-sets, ru-RU
AZURE_PHONES = VOWELS | _PLAIN | _SOFT

# Wiktionary's narrower symbols → the nearest phone in Azure's table.
_SYMBOLS = str.maketrans(
    {
        "ɐ": "ʌ",
        "e": "ɛ",
        "o": "ɔ",
        "ɵ": "ɔ",
        "æ": "a",
        "ʉ": "u",
        "ʊ": "u",
        "ɫ": "l",
        "ɡ": "g",  # U+0261 → the ASCII g the table uses
        "ˌ": None,
        ".": None,
    }
)
_OPTIONAL = re.compile(r"\([^)]*\)|⁽[^⁾]*⁾")
_TOKEN = re.compile(r"ˈ|t͡s|t͡ɕ|ɕ|[a-zəɛɪɨɔʂʐʌ]ʲ?")
_VOWEL_LETTERS = "аеёиоуыэюя"
_ACUTE = "\u0301"


def _phones(ipa: str) -> list[str] | None:
    """Split into Azure phones and stress marks, or None if some symbol has no match."""
    text = _OPTIONAL.sub("", ipa.strip("[]/")).translate(_SYMBOLS)
    phones: list[str] = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            return None
        phone = match.group()
        pos = match.end()
        if phone == "ɕ":
            phone = "ɕː"
        if text.startswith("ː", pos):  # other long consonants (идти́) have no phone of their own
            pos += 1
        if phone != STRESS and phone not in AZURE_PHONES:
            return None
        phones.append(phone)
    return phones


def _syllables(phones: list[str]) -> tuple[list[list[str]], int | None] | None:
    """Syllables and the index of the stressed one. Wiktionary's stress mark starts a
    syllable; any other break goes before the last consonant between two vowels."""
    if phones.count(STRESS) > 1:
        return None
    syllables: list[list[str]] = [[]]
    stressed: int | None = None
    has_vowel = False
    for phone in phones:
        if phone == STRESS:
            if has_vowel:
                syllables.append([])
                has_vowel = False
            stressed = len(syllables) - 1
        elif phone in VOWELS:
            if has_vowel:
                current = syllables[-1]
                onset = [current.pop()] if current[-1] not in VOWELS else []
                syllables.append(onset)
            syllables[-1].append(phone)
            has_vowel = True
        else:
            syllables[-1].append(phone)
    return (syllables, stressed) if has_vowel else None


def _spelled_stress(word: str) -> tuple[int, int | None]:
    """Vowel count of a spelling and the index of its stressed vowel (acute, else ё)."""
    count = 0
    acute: list[int] = []
    yo: list[int] = []
    for letter in word.lower():
        if letter == _ACUTE:
            acute.append(count - 1)
        elif letter in _VOWEL_LETTERS:
            if letter == "ё":
                yo.append(count)
            count += 1
    marks = acute or yo
    return count, marks[0] if len(marks) == 1 else None


def syllable_count(word: str) -> int:
    return _spelled_stress(word)[0]


def azure_ipa(stressed: str, ipas: Iterable[str]) -> str | None:
    """The first of Wiktionary's `ipas` that fits `stressed`, spelled for Azure
    ("замо́к", "[zɐˈmok]" → "zʌ.ˈmɔk"), or None if none does."""
    count, target = _spelled_stress(stressed)
    for ipa in ipas:
        phones = _phones(ipa)
        parsed = _syllables(phones) if phones else None
        if parsed is None:
            continue
        syllables, index = parsed
        if len(syllables) != count or (count > 1 and (target is None or index != target)):
            continue
        return ".".join(
            (STRESS if count > 1 and i == index else "") + "".join(s)
            for i, s in enumerate(syllables)
        )
    return None
