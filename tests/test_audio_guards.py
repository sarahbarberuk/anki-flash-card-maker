"""The guards on what is sent to Azure: where the key goes, how fast, how much, and what the
user is told (issue #5). Each was once removable without any test failing."""

from __future__ import annotations

import threading
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fake_tts import FakeTTS, silent_mp3

from anki_flashcard_maker.audio import client, synth
from anki_flashcard_maker.audio.cache import AudioCache
from anki_flashcard_maker.audio.client import AzureBackend, TTSRequestFailed
from anki_flashcard_maker.audio.phonemes import AZURE_PHONES, azure_ipa
from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.audio.synth import CharBudget, synthesize
from anki_flashcard_maker.cli import build_parser, main
from anki_flashcard_maker.wiktionary.load import build_db, iter_entries

REAL_OPEN = client._open  # taken before conftest's no_real_tts replaces it
VOICE = "ru-RU-SvetlanaNeural"
KEY = "s3cret-key"
NO_IPA = Path(__file__).parent / "fixtures" / "kaikki_no_ipa.jsonl"


@pytest.fixture
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_SPEECH_KEY", KEY)
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")


# Where the key goes


class _Server(HTTPServer):
    """Records the key each request carries. Redirects to `target` if there is one."""

    def __init__(self, status: int = 200, target: str = "") -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.status, self.target = status, target
        self.keys: list[str | None] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/"


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def _reply(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.keys.append(self.headers.get("Ocp-Apim-Subscription-Key"))
        body = b"" if self.server.target else silent_mp3()
        self.send_response(self.server.status)
        if self.server.target:
            self.send_header("Location", self.server.target)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def elsewhere() -> Iterator[_Server]:
    with _Server() as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.usefixtures("credentials")
def test_a_redirect_never_gets_the_key(
    monkeypatch: pytest.MonkeyPatch, elsewhere: _Server, status: int
) -> None:
    """Over real sockets: "Azure" redirects the client's own request to another server."""
    with _Server(status, elsewhere.url) as azure:
        threading.Thread(target=azure.serve_forever, daemon=True).start()

        def opener(request: urllib.request.Request) -> bytes:
            request.full_url = azure.url
            return REAL_OPEN(request)

        monkeypatch.setattr(client, "_open", opener)
        error = ""
        try:
            AzureBackend().synthesize("<speak/>")
        except TTSRequestFailed as err:
            error = str(err)
        azure.shutdown()
    assert azure.keys == [KEY]  # the key was sent, so it could have leaked
    assert elsewhere.keys == []  # first, so a leak is what a failure shows
    assert str(status) in error


# What is asked for, how fast and how much


@pytest.mark.usefixtures("credentials")
def test_exact_output_format(monkeypatch: pytest.MonkeyPatch) -> None:
    formats: list[str | None] = []

    def opener(request: urllib.request.Request) -> bytes:
        formats.append(request.get_header("X-microsoft-outputformat"))
        return silent_mp3()

    monkeypatch.setattr(client, "_open", opener)
    AzureBackend().synthesize("<speak/>")
    assert formats == ["audio-24khz-48kbitrate-mono-mp3"]


@pytest.mark.parametrize(("clips", "expected"), [(20, []), (21, [60]), (41, [60, 60])])
@pytest.mark.usefixtures("credentials")
def test_the_real_client_keeps_to_20_requests_a_minute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clips: int, expected: list[int]
) -> None:
    """The free tier's limit, with the pacing a real run gets and only the clock replaced."""
    now = 0.0
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        sleeps.append(seconds)
        now += seconds

    real_pacer = synth.Pacer
    monkeypatch.setattr(synth, "Pacer", lambda limit: real_pacer(limit, lambda: now, sleep))
    monkeypatch.setattr(client, "_open", lambda request: silent_mp3())
    wanted = [Clip(VOICE, str(n)) for n in range(clips)]
    outcome = synthesize(wanted, AzureBackend(), AudioCache(tmp_path), CharBudget(1000))
    assert len(outcome.files) == clips
    assert sleeps == expected


@pytest.mark.parametrize("command", ["deck", "audio-sample"])
def test_default_character_cap(command: str) -> None:
    assert build_parser().parse_args([command]).max_tts_chars == 50_000


# Words whose stress Wiktionary cannot give


def test_words_without_usable_ipa_are_named_and_sent_plain(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "ru.sqlite"
    build_db(NO_IPA, db)
    (tmp_path / "t.txt").write_text("Он отжал. Он тасует.", encoding="utf-8")
    args = ["deck", str(tmp_path / "t.txt"), "-o", str(tmp_path / "out.apkg"), "--db", str(db)]
    tts = FakeTTS()
    assert main([*args, "--no-ai", "--audio-cache", str(tmp_path / "a")], tts_backend=tts) == 0
    errors = capsys.readouterr().err
    assert "the voice chose the stress: " in errors
    named = set(errors.split("the voice chose the stress: ")[1].splitlines()[0].split(", "))
    assert {"отжа́ть", "отжима́ть", "перетасова́ть"} <= named
    assert "тасова́ть" not in named  # it has a usable IPA
    bodies = {ssml.split('Neural">')[1].split("</voice>")[0] for ssml in tts.calls}
    assert {"отжать", "отжимать", "перетасовать"} <= bodies
    assert any('ph="tə.sʌ.ˈvatʲ">тасовать' in body for body in bodies)


def test_a_phone_azure_lacks_gives_no_ipa() -> None:
    found = {e.word: azure_ipa(e.stressed, e.ipa) for e in iter_entries(NO_IPA) if e.ipa}
    assert found["отжать"] is None and found["отжимать"] is None
    assert found["тасовать"] == "tə.sʌ.ˈvatʲ"


def test_phones_match_microsofts_table() -> None:
    """Copied on 2026-12-23 from the ru-RU table at
    learn.microsoft.com/azure/ai-services/speech-service/speech-ssml-phonetic-sets"""
    vowels = "a ʌ ə ɛ i ɪ ɨ ɔ u"
    consonants = (
        "p pʲ b bʲ t tʲ d dʲ k kʲ g gʲ x xʲ f fʲ v vʲ s sʲ z zʲ ʂ ʐ t͡s t͡ɕ ɕː m mʲ n nʲ l lʲ r rʲ j"
    )
    assert set(f"{vowels} {consonants}".split()) == AZURE_PHONES
