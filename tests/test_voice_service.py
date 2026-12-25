"""The voice service can be replaced without changing deck making (D52, D57)."""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fake_ai import FakeBackend, echo_lemma
from fake_tts import FakeTTS, OtherVoice

from anki_flashcard_maker import usage
from anki_flashcard_maker.apkg import note_guid
from anki_flashcard_maker.audio.cache import AudioCache, file_name
from anki_flashcard_maker.audio.client import AzureBackend
from anki_flashcard_maker.audio.ssml import Clip, phoneme_body
from anki_flashcard_maker.audio.synth import CharBudget, Pacer, synthesize
from anki_flashcard_maker.audio.voice import TTSRateLimited, TTSRefused, VoiceService
from anki_flashcard_maker.cli import main
from anki_flashcard_maker.notes import FIELDS
from anki_flashcard_maker.usage import MonthlyLimitReached, UsageLedger

SVETLANA = "ru-RU-SvetlanaNeural"
AUDIO = {"WordAudio", "SentenceAudio"}


def _deck(
    tmp_path: Path, db_path: Path, service: VoiceService, *extra: str, ai: FakeBackend | None = None
) -> int:
    (tmp_path / "t.txt").write_text("Он находит замок.", encoding="utf-8")
    args = ["deck", str(tmp_path / "t.txt"), "-o", str(tmp_path / "out.apkg"), "--db", str(db_path)]
    args += ["--ai-cache", str(tmp_path / "ai.sqlite"), "--audio-cache", str(tmp_path / "audio")]
    return main([*args, *extra], ai_backend=ai or FakeBackend(echo_lemma), tts_backend=service)


def _read(tmp_path: Path) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """Fields by note GUID, and what each media file says it was made from."""
    with zipfile.ZipFile(tmp_path / "out.apkg") as z:
        z.extract("collection.anki2", tmp_path)
        names: dict[str, str] = json.loads(z.read("media"))
        media = {name: z.read(index).decode(errors="ignore") for index, name in names.items()}
    con = sqlite3.connect(tmp_path / "collection.anki2")
    rows = con.execute("SELECT guid, flds FROM notes").fetchall()
    con.close()
    return {g: dict(zip(FIELDS, f.split("\x1f"), strict=True)) for g, f in rows}, media


# Azure's clips keep their names


def test_azure_clips_keep_the_names_they_already_have() -> None:
    """Computed before there were other services. If one changes, every clip is paid for again
    and every deck adds its media to Anki a second time."""
    assert file_name(Clip(SVETLANA, "Он хочет.")) == "ankimaker-30fed62c94e30bc7e5180815.mp3"
    clip, stressed = AzureBackend().word("ru-RU-DmitryNeural", "замо́к", ["[zɐˈmok]"])
    assert stressed
    assert clip == Clip("ru-RU-DmitryNeural", phoneme_body("замок", "zʌ.ˈmɔk"))
    assert file_name(clip) == "ankimaker-55540b088932b167f451e020.mp3"
    sentence = AzureBackend().sentence(SVETLANA, "Он хочет.")
    assert file_name(sentence) == "ankimaker-30fed62c94e30bc7e5180815.mp3"


# A second service


def test_another_service_makes_the_same_deck_in_its_own_way(tmp_path: Path, db_path: Path) -> None:
    assert _deck(tmp_path, db_path, FakeTTS()) == 0
    azure, azure_media = _read(tmp_path)
    other = OtherVoice()
    assert _deck(tmp_path, db_path, other) == 0
    notes, media = _read(tmp_path)
    # Its own requests: a + for the stress, and nothing of Azure's.
    assert {"anna|наход+ить", "anna|найт+и"} <= set(other.sent)
    assert "anna|Я хочу находить это сегодня утром." in other.sent
    assert not [r for r in other.sent if "<" in r or "ˈ" in r]
    # The same cards, except for the sound, which is all the other service's.
    assert notes.keys() == azure.keys()
    for guid, fields in notes.items():
        verb = {"AspectPair"} if fields["AspectPair"] else set()  # the other form's button (D60)
        assert {name for name in FIELDS if fields[name] != azure[guid][name]} == AUDIO | verb
        words = [re.sub(r"<audio [^>]*>", "", n["AspectPair"]) for n in (fields, azure[guid])]
        assert words[0] == words[1]
    assert len(media) == len(azure_media) and not media.keys() & azure_media.keys()
    assert all("other-v1|anna|" in made_from for made_from in media.values())


def test_each_play_button_has_its_own_word(tmp_path: Path, db_path: Path) -> None:
    assert _deck(tmp_path, db_path, OtherVoice()) == 0
    notes, media = _read(tmp_path)
    fields = notes[note_guid("находить")]
    (own,) = re.findall(r'src="([^"]+)"', fields["WordAudio"])
    (other,) = re.findall(r'найти́<span class="audio"><audio src="([^"]+)"', fields["AspectPair"])
    assert "anna|наход+ить" in media[own] and "anna|найт+и" in media[other]


def test_clips_from_different_services_are_never_mixed_up(tmp_path: Path, db_path: Path) -> None:
    """Even with the same voice name and the same sentence, over one cache."""
    azure, other, third = FakeTTS(), OtherVoice(), OtherVoice(name="other-v2")
    same = ["--voice", SVETLANA]
    seen: dict[str, str] = {}
    for service in (azure, other, third):
        assert _deck(tmp_path, db_path, service, *same) == 0
        _, media = _read(tmp_path)
        assert not seen.keys() & media.keys()
        seen |= media
    assert len(azure.calls) == len(other.sent) == len(third.sent) == len(seen) / 3
    # Going back to each one finds its own clips and sends nothing.
    for service in (FakeTTS(), OtherVoice(), OtherVoice(name="other-v2")):
        assert _deck(tmp_path, db_path, service, *same) == 0
        assert (service.calls if isinstance(service, FakeTTS) else service.sent) == []
        _, media = _read(tmp_path)
        assert media.items() <= seen.items()


@pytest.mark.parametrize("service", ["azure", "other-v1", "silero-v5"])
def test_every_service_has_the_voice_in_its_clip_names(service: str) -> None:
    """Or a new voice would be given the old one's clips."""
    clips = [Clip(voice, body, service) for voice in ("anna", "boris") for body in ("дом", "кот")]
    assert len({file_name(clip) for clip in clips}) == 4


def test_changing_another_services_voice_makes_new_clips(tmp_path: Path, db_path: Path) -> None:
    anna, boris = OtherVoice(), OtherVoice()
    assert _deck(tmp_path, db_path, anna, "--voice", "anna") == 0
    assert _deck(tmp_path, db_path, boris, "--voice", "boris") == 0
    assert len(boris.sent) == len(anna.sent) > 0
    _, media = _read(tmp_path)
    assert media and all("other-v1|boris|" in made_from for made_from in media.values())


def test_a_clip_is_never_sent_to_another_service(tmp_path: Path) -> None:
    """Such as a new service that forgets to put its name on its clips."""
    other = OtherVoice()
    with pytest.raises(ValueError, match="azure"):
        synthesize([Clip("anna", "дом")], other, AudioCache(tmp_path), CharBudget(99))
    assert other.sent == []


def test_missing_sound_and_the_check_work_for_any_service(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ai = FakeBackend(echo_lemma)
    off = OtherVoice(check_error=TTSRefused("the program isn't installed"))
    assert _deck(tmp_path, db_path, off, ai=ai) == 1
    assert off.checks == 1 and off.sent == [] and ai.calls == []
    assert "the program isn't installed" in capsys.readouterr().err
    halfway = OtherVoice(errors=[TTSRefused("it stopped")])
    assert _deck(tmp_path, db_path, halfway) == 1
    assert not (tmp_path / "out.apkg").exists()
    halfway = OtherVoice(errors=[TTSRefused("it stopped")])
    assert _deck(tmp_path, db_path, halfway, "--allow-missing-sound") == 0


def test_the_dry_run_and_messages_name_no_other_limits(
    tmp_path: Path,
    db_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _deck(tmp_path, db_path, OtherVoice(), "--dry-run") == 0
    assert "Audio with anna" in capsys.readouterr().out
    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: None)
    assert _deck(tmp_path, db_path, OtherVoice(errors=[TTSRateLimited(5)])) == 0
    assert "Other's rate limit was reached" in capsys.readouterr().err


# Every voice that costs money goes through the monthly limits


def test_any_paid_service_is_counted_and_stopped(
    tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service only says that it costs money; the counting isn't its own work."""
    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: None)
    usage.SETTINGS_PATH.write_text("[monthly_limits]\nazure_characters = 60\n", encoding="utf-8")
    paid = OtherVoice(counts_towards="azure", errors=[TTSRateLimited(1)])
    assert _deck(tmp_path, db_path, paid, "--no-ai") == 1
    assert len(paid.sent) >= 2  # the first was sent twice, and counted twice
    assert UsageLedger().used("azure") == sum(map(len, paid.sent)) <= 60
    assert not (tmp_path / "out.apkg").exists()


def test_a_request_is_counted_before_it_is_sent() -> None:
    seen: list[int] = []

    class Paid(OtherVoice):
        def _send(self, request: str) -> bytes:
            seen.append(UsageLedger().used("azure"))
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        Paid(counts_towards="azure").synthesize("12345")
    assert seen == [5] and UsageLedger().used("azure") == 5
    usage.SETTINGS_PATH.write_text("[monthly_limits]\nazure_characters = 9\n", encoding="utf-8")
    with pytest.raises(MonthlyLimitReached):
        Paid(counts_towards="azure").synthesize("12345")
    assert len(seen) == 1


def test_a_service_must_say_whether_it_costs_money() -> None:
    class Unsaid(OtherVoice):
        counts_towards = VoiceService.counts_towards  # type: ignore[assignment]

    assert "counts_towards" in VoiceService.__abstractmethods__
    with pytest.raises(TypeError, match="counts_towards"):
        type("Unsaid", (Unsaid,), {})()


def test_azure_costs_money_and_a_free_service_is_not_counted(tmp_path: Path, db_path: Path) -> None:
    assert AzureBackend().counts_towards == "azure"
    assert _deck(tmp_path, db_path, OtherVoice(), "--no-ai") == 0
    assert not usage.USAGE_PATH.exists()
