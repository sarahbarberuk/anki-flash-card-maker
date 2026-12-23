"""Phonemes, SSML, the Azure client, the cache and the synth loop (no network)."""

from __future__ import annotations

import io
import re
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest
from fake_tts import FakeTTS, silent_mp3

from anki_flashcard_maker.audio.cache import AudioCache, file_name
from anki_flashcard_maker.audio.client import (
    AzureBackend,
    TTSCredentialsError,
    TTSRateLimited,
    TTSRefused,
    TTSRequestFailed,
)
from anki_flashcard_maker.audio.phonemes import AZURE_PHONES, VOWELS, azure_ipa
from anki_flashcard_maker.audio.ssml import Clip, phoneme_body, text_body
from anki_flashcard_maker.audio.synth import CharBudget, Pacer, minimum_seconds, synthesize
from anki_flashcard_maker.wiktionary.load import iter_entries

FIXTURE = Path(__file__).parent / "fixtures" / "kaikki_sample.jsonl"
VOICE = "ru-RU-SvetlanaNeural"
KEY = "s3cret-key"


# IPA strings are copied from the Wiktionary dump.
@pytest.mark.parametrize(
    ("stressed", "ipas", "expected"),
    [
        ("за́мок", ["[ˈzamək]"], "ˈza.mək"),
        ("замо́к", ["[zɐˈmok]"], "zʌ.ˈmɔk"),
        ("сего́дня", ["[sʲɪˈvodʲnʲə]"], "sʲɪ.ˈvɔdʲ.nʲə"),
        ("лёгкий", ["[ˈlʲɵxʲkʲɪj]"], "ˈlʲɔxʲ.kʲɪj"),
        ("стать", ["[statʲ]"], "statʲ"),
        ("идти́", ["[ɪˈtʲːi]"], "ɪ.ˈtʲi"),
        ("сча́стье", ["[ˈɕːæsʲtʲje]"], "ˈɕːasʲtʲ.jɛ"),
        ("компью́тер", ["[kɐm⁽ʲ⁾ˈp⁽ʲ⁾jutɨr]"], "kʌm.ˈpju.tɨr"),
        # The first one that fits the spelling is used.
        ("сего́дня", ["[ˈsʲɵdʲnʲə]", "[sʲɪˈvodʲnʲə]"], "sʲɪ.ˈvɔdʲ.nʲə"),
        ("апо́строф", ["[ɐpɐˈstrof]"], None),  # stress differs from the spelling
        ("штука", ["[ˈʂtukə]"], None),  # the spelling shows no stress to check against
        ("господь", ["[ɣɐˈspotʲ]"], None),  # ɣ is not an Azure phone
        ("ба́бье ле́то", ["[ˈbab⁽ʲ⁾jə ˈlʲetə]"], None),
        ("дом", [], None),
    ],
)
def test_azure_ipa(stressed: str, ipas: list[str], expected: str | None) -> None:
    assert azure_ipa(stressed, ipas) == expected


def test_every_fixture_word_converts_to_known_phones() -> None:
    phone = "|".join(sorted(map(re.escape, AZURE_PHONES), key=len, reverse=True))
    converted = {e.stressed: azure_ipa(e.stressed, e.ipa) for e in iter_entries(FIXTURE)}
    assert [w for w, ipa in converted.items() if ipa is None] == []
    for ipa in converted.values():
        assert ipa is not None
        assert re.fullmatch(rf"(?:ˈ|\.|{phone})+", ipa)


def test_every_syllable_is_dotted_and_the_stress_mark_opens_one() -> None:
    """Azure's rule for ipa: a stress mark before a syllable works only if all of the word's
    syllables are marked; otherwise the syllable before the mark is stressed."""
    words = [(e.stressed, e.ipa) for e in iter_entries(FIXTURE)]
    words.append(("сего́дня", ("[sʲɪˈvodʲnʲə]",)))
    for stressed, ipas in words:
        ipa = azure_ipa(stressed, ipas)
        assert ipa is not None
        syllables = ipa.split(".")
        assert all(sum(c in VOWELS for c in s) == 1 for s in syllables), ipa
        assert all("ˈ" not in s[1:] for s in syllables), ipa
        assert ipa.count("ˈ") == (1 if len(syllables) > 1 else 0), ipa


def test_exact_ssml_for_a_stressed_word() -> None:
    ipa = azure_ipa("замо́к", ["[zɐˈmok]"])
    assert ipa is not None
    assert Clip(VOICE, phoneme_body("замок", ipa)).ssml == (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="ru-RU">'
        '<voice name="ru-RU-SvetlanaNeural">'
        '<phoneme alphabet="ipa" ph="zʌ.ˈmɔk">замок</phoneme></voice></speak>'
    )


def test_ssml_is_escaped_and_markup_is_billed() -> None:
    clip = Clip(VOICE, text_body("Он & <я>"))
    assert "Он &amp; &lt;я&gt;</voice>" in clip.ssml
    body = phoneme_body("замок", "zʌ.ˈmɔk")
    assert body == '<phoneme alphabet="ipa" ph="zʌ.ˈmɔk">замок</phoneme>'
    assert Clip(VOICE, body).chars == len(body)


def _credentials(monkeypatch: pytest.MonkeyPatch, region: str = "westeurope") -> None:
    monkeypatch.setenv("AZURE_SPEECH_KEY", KEY)
    monkeypatch.setenv("AZURE_SPEECH_REGION", region)


def _reply(monkeypatch: pytest.MonkeyPatch, reply: bytes | Exception) -> list[object]:
    seen: list[object] = []

    def fake_open(request: object) -> bytes:
        seen.append(request)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr("anki_flashcard_maker.audio.client._open", fake_open)
    return seen


def test_client_request(monkeypatch: pytest.MonkeyPatch) -> None:
    _credentials(monkeypatch)
    seen = _reply(monkeypatch, b"mp3")
    ssml = Clip(VOICE, "дом").ssml
    assert AzureBackend().synthesize(ssml) == b"mp3"
    (request,) = seen
    assert isinstance(request, urllib.request.Request)
    assert request.full_url == "https://westeurope.tts.speech.microsoft.com/cognitiveservices/v1"
    assert request.data == ssml.encode()
    headers = {k.lower(): v for k, v in request.header_items()}
    assert headers["ocp-apim-subscription-key"] == KEY
    assert headers["content-type"] == "application/ssml+xml"
    assert headers["x-microsoft-outputformat"].endswith("mp3")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (400, TTSRequestFailed),
        (401, TTSCredentialsError),
        (403, TTSRefused),
        (429, TTSRateLimited),
        (302, TTSRequestFailed),
    ],
)
def test_client_http_errors_never_show_the_key(
    monkeypatch: pytest.MonkeyPatch, code: int, expected: type[Exception]
) -> None:
    _credentials(monkeypatch)
    headers = Message()
    headers["Retry-After"] = "7"
    _reply(monkeypatch, urllib.error.HTTPError("https://x", code, KEY, headers, io.BytesIO()))
    with pytest.raises(expected) as caught:
        AzureBackend().synthesize("<speak/>")
    assert KEY not in str(caught.value)
    if isinstance(caught.value, TTSRateLimited):
        assert caught.value.retry_after == 7


def test_client_network_failure_and_empty_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    _credentials(monkeypatch)
    _reply(monkeypatch, urllib.error.URLError("down"))
    with pytest.raises(TTSRefused, match="reach"):
        AzureBackend().synthesize("<speak/>")
    _reply(monkeypatch, b"")
    with pytest.raises(TTSRequestFailed, match="empty"):
        AzureBackend().synthesize("<speak/>")


def test_client_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TTSCredentialsError, match=r"AZURE_SPEECH_KEY.*AZURE_SPEECH_REGION"):
        AzureBackend().synthesize("<speak/>")
    _credentials(monkeypatch, "evil.example/x")
    with pytest.raises(TTSCredentialsError, match="region name"):
        AzureBackend().synthesize("<speak/>")


def test_cache_names_are_deterministic(tmp_path: Path) -> None:
    clip = Clip(VOICE, "дом")
    assert file_name(clip) == file_name(Clip(VOICE, "дом"))
    assert re.fullmatch(r"ankimaker-[0-9a-f]{24}\.mp3", file_name(clip))
    assert len({file_name(c) for c in (clip, Clip("other", "дом"), Clip(VOICE, "дым"))}) == 3
    cache = AudioCache(tmp_path / "audio")
    assert cache.get(clip) is None
    path = cache.put(clip, silent_mp3())
    assert cache.get(clip) == path
    assert [p.name for p in path.parent.iterdir()] == [file_name(clip)]


def test_nothing_is_made_twice(tmp_path: Path) -> None:
    cache = AudioCache(tmp_path)
    a, b = Clip(VOICE, "дом"), Clip(VOICE, "пять")
    first = FakeTTS()
    budget = CharBudget(100)
    outcome = synthesize([a, b, a], first, cache, budget)
    assert len(first.calls) == outcome.requests == 2
    assert budget.used == 7
    again = FakeTTS()
    outcome = synthesize([a, b], again, cache, CharBudget(0))  # cached clips ignore the cap
    assert again.calls == [] and outcome.hits == 2 and set(outcome.files) == {a, b}


def test_character_cap(tmp_path: Path) -> None:
    a, b = Clip(VOICE, "дом"), Clip(VOICE, "пять")
    budget = CharBudget(6)
    outcome = synthesize([a, b], FakeTTS(), AudioCache(tmp_path), budget)
    assert set(outcome.files) == {a} and outcome.capped == [b] and budget.used == 3


def test_failures_are_reported_and_not_cached(tmp_path: Path) -> None:
    a, b, c = (Clip(VOICE, w) for w in ("дом", "пять", "ёж"))
    cache = AudioCache(tmp_path)
    tts = FakeTTS(errors=[TTSRequestFailed("HTTP 400"), TTSRefused("quota")])
    outcome = synthesize([a, b, c], tts, cache, CharBudget(100))
    assert outcome.failed == {a: "HTTP 400", b: "quota", c: "quota"}
    assert len(tts.calls) == 2  # nothing is sent after a refusal
    assert cache.get(a) is None


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_pacing_and_minimum_time(tmp_path: Path) -> None:
    clock = Clock()
    clips = [Clip(VOICE, str(n)) for n in range(5)]
    pacer = Pacer(2, lambda: clock.now, clock.sleep)
    synthesize(clips, FakeTTS(), AudioCache(tmp_path), CharBudget(99), pacer=pacer)
    assert clock.sleeps == [60, 60]
    assert minimum_seconds(5, 2) == 120
    assert minimum_seconds(20, 20) == minimum_seconds(0, 20) == 0


def test_rate_limit_retries_count_towards_the_cap(tmp_path: Path) -> None:
    clock = Clock()
    pacer = Pacer(None, lambda: clock.now, clock.sleep)
    clip, other = Clip(VOICE, "дом"), Clip(VOICE, "ёж")
    tts = FakeTTS(errors=[TTSRateLimited(7), TTSRateLimited()])
    budget = CharBudget(100)
    outcome = synthesize([clip], tts, AudioCache(tmp_path / "a"), budget, pacer=pacer)
    assert set(outcome.files) == {clip} and clock.sleeps == [7, 60] and budget.used == 9
    tts = FakeTTS(errors=[TTSRateLimited(1)] * 3)
    outcome = synthesize(
        [clip, other], tts, AudioCache(tmp_path / "b"), CharBudget(100), pacer=pacer
    )
    assert set(outcome.failed) == {clip, other} and len(tts.calls) == 3
