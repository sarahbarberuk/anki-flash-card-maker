"""What `deck` does when Azure misbehaves: bad voice, no audio at all, cut replies, replies that
are not audio, and long waits (D44-D47)."""

from __future__ import annotations

import io
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fake_tts import FRAME, FakeTTS, silent_mp3

from anki_flashcard_maker.audio import client
from anki_flashcard_maker.audio.cache import AudioCache, file_name
from anki_flashcard_maker.audio.client import AzureBackend, TTSRateLimited, TTSRefused
from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.audio.synth import CharBudget, Pacer, synthesize
from anki_flashcard_maker.cli import main

REAL_OPEN = client._open  # taken before conftest's no_real_tts replaces it
VOICE = "ru-RU-SvetlanaNeural"
OLD_DECK = b"the deck from last time"

Opener = Callable[[urllib.request.Request], bytes]


@pytest.fixture
def run(tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., int]:
    """`deck` over an existing out.apkg, with the real AzureBackend on top of a fake network."""
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")
    out = tmp_path / "out.apkg"
    out.write_bytes(OLD_DECK)

    def run(text: str, opener: Opener, *extra: str) -> int:
        monkeypatch.setattr(client, "_open", opener)
        (tmp_path / "t.txt").write_text(text, encoding="utf-8")
        args = ["deck", str(tmp_path / "t.txt"), "-o", str(out), "--db", str(db_path), "--no-ai"]
        return main([*args, "--audio-cache", str(tmp_path / "audio"), *extra])

    return run


def _http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://x", code, "", headers, io.BytesIO())


def _azure(voices: list[str], sent: list[str]) -> Opener:
    """Azure as documented: a list of voices, and HTTP 400 for a voice that is not on it."""

    def opener(request: urllib.request.Request) -> bytes:
        if request.full_url.endswith("/cognitiveservices/voices/list"):
            assert request.get_method() == "GET"
            return json.dumps([{"ShortName": v} for v in voices]).encode()
        assert isinstance(request.data, bytes)
        ssml = request.data.decode()
        sent.append(ssml)
        if not any(f'<voice name="{v}">' in ssml for v in voices):
            raise _http_error(400)
        return silent_mp3(ssml)

    return opener


# 2. A rejected voice, or no audio at all


def test_rejected_voice_writes_no_deck(
    run: Callable[..., int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Even when some of the notes already have cached clips in that voice."""
    out = tmp_path / "out.apkg"
    assert run("Он находит.", _azure([VOICE], [])) == 0
    out.write_bytes(OLD_DECK)
    capsys.readouterr()
    sent: list[str] = []
    assert run("Он находит замок.", _azure(["ru-RU-DmitryNeural"], sent)) == 1
    assert out.read_bytes() == OLD_DECK
    captured = capsys.readouterr()
    assert f"error: Azure has no voice named {VOICE}" in captured.err
    assert "Wrote" not in captured.out
    assert len(sent) == 1  # the other clips would be rejected too, so they are not sent


@pytest.mark.parametrize("code", [400, 403, 429, 503])
def test_no_audio_at_all_writes_no_deck(
    run: Callable[..., int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: None)

    def opener(request: urllib.request.Request) -> bytes:
        raise _http_error(code)

    assert run("Он находит замок.", opener) == 1
    assert (tmp_path / "out.apkg").read_bytes() == OLD_DECK
    captured = capsys.readouterr()
    assert "error: no audio could be made" in captured.err and str(code) in captured.err
    assert "Wrote" not in captured.out


def test_one_failed_clip_writes_a_deck_only_if_allowed(
    run: Callable[..., int], tmp_path: Path
) -> None:
    """HTTP 400 for one word, in a voice Azure has, is that word's problem."""
    healthy = _azure([VOICE], [])

    def opener(request: urllib.request.Request) -> bytes:
        if isinstance(request.data, bytes) and "найти" in request.data.decode():
            raise _http_error(400)
        return healthy(request)

    assert run("Он находит замок.", opener) == 1
    assert (tmp_path / "out.apkg").read_bytes() == OLD_DECK
    assert run("Он находит замок.", opener, "--allow-missing-sound") == 0
    assert (tmp_path / "out.apkg").read_bytes() != OLD_DECK


# 3. A connection cut mid-reply, over a real socket


@pytest.fixture
def cut_server() -> Iterator[str]:
    """Promises 1,000 bytes, sends 3 and hangs up."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"ID3")

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


def _via(url: str) -> Opener:
    """The client's own network code, sent to `url` instead of Azure."""

    def opener(request: urllib.request.Request) -> bytes:
        return REAL_OPEN(urllib.request.Request(url, data=request.data, method="POST"))

    return opener


def test_connection_cut_mid_reply_is_a_network_error(
    cut_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")
    monkeypatch.setattr(client, "_open", _via(cut_server))
    with pytest.raises(TTSRefused, match="reach"):
        AzureBackend().synthesize("<speak/>")


def test_deck_survives_a_cut_connection(
    run: Callable[..., int], cut_server: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The clips made before the cut are kept, as for any other network error."""
    healthy, cut = _azure([VOICE], []), _via(cut_server)
    calls = 0

    def opener(request: urllib.request.Request) -> bytes:
        nonlocal calls
        calls += 1
        return healthy(request) if calls == 1 else cut(request)

    assert run("Он находит замок.", opener, "--allow-missing-sound") == 0
    assert calls == 2
    assert "Audio stopped early: could not reach Azure" in capsys.readouterr().err


# 4. Only MP3 audio is cached

NOT_MP3 = [
    b"<html>login</html>",
    b"ID3",
    b"ID3" + b"<speak/>" * 50,  # a tag with no audio after it
    b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(400),
    b"\xff\xf3\x64\xc4" + b"x" * 400,  # one frame header, then no second frame
    FRAME * 3 + b"<html>" + bytes(400),
    FRAME * 3 + FRAME[:50],  # cut short
]


@pytest.mark.parametrize("reply", NOT_MP3)
def test_reply_that_is_not_mp3_is_a_failure(tmp_path: Path, reply: bytes) -> None:
    class Backend(FakeTTS):
        def synthesize(self, ssml: str) -> bytes:
            return reply

    clip = Clip(VOICE, "дом")
    outcome = synthesize([clip], Backend(), AudioCache(tmp_path), CharBudget(100))
    assert outcome.files == {}
    assert "not MP3" in outcome.failed[clip]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("cached", [b"", *NOT_MP3])
def test_bad_cached_file_is_made_again(tmp_path: Path, cached: bytes) -> None:
    clip = Clip(VOICE, "дом")
    path = tmp_path / file_name(clip)
    path.write_bytes(cached)
    tts = FakeTTS()
    outcome = synthesize([clip], tts, AudioCache(tmp_path), CharBudget(100))
    assert len(tts.calls) == 1 and outcome.hits == 0
    assert path.read_bytes() == silent_mp3(clip.ssml)


def test_a_clip_cut_short_while_saving_never_gets_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Path.write_bytes

    def full(self: Path, data: bytes) -> int:
        real(self, data[: len(data) // 2])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full)
    clip = Clip(VOICE, "дом")
    with pytest.raises(OSError):
        AudioCache(tmp_path).put(clip, silent_mp3("x"))
    assert not (tmp_path / file_name(clip)).exists()


@pytest.mark.parametrize("audio", [FRAME * 2, silent_mp3("x"), FRAME * 9 + b"TAG" + bytes(125)])
def test_good_cached_file_is_reused(tmp_path: Path, audio: bytes) -> None:
    clip = Clip(VOICE, "дом")
    (tmp_path / file_name(clip)).write_bytes(audio)
    tts = FakeTTS()
    assert synthesize([clip], tts, AudioCache(tmp_path), CharBudget(0)).hits == 1
    assert tts.calls == []


# 5. Retry-After


def test_long_retry_after_is_capped_and_announced(
    run: Callable[..., int], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    waits: list[tuple[float, str]] = []

    def pause(self: Pacer, seconds: float) -> None:
        waits.append((seconds, capsys.readouterr().err))  # what the user sees before the wait

    monkeypatch.setattr(Pacer, "pause", pause)
    healthy = _azure([VOICE], [])
    replies: list[Exception] = [_http_error(429, "86400"), _http_error(429, "7")]

    def opener(request: urllib.request.Request) -> bytes:
        if replies:
            raise replies.pop(0)
        return healthy(request)

    assert run("Он находит.", opener) == 0
    assert [seconds for seconds, _ in waits] == [120, 7]
    assert "waiting 120 seconds" in waits[0][1] and "86400" in waits[0][1]
    assert "waiting 7 seconds" in waits[1][1]


def test_wait_without_retry_after_is_one_minute(tmp_path: Path) -> None:
    sleeps: list[float] = []
    pacer = Pacer(None, lambda: 0.0, sleeps.append)
    tts = FakeTTS(errors=[TTSRateLimited()])
    synthesize([Clip(VOICE, "дом")], tts, AudioCache(tmp_path), CharBudget(99), pacer=pacer)
    assert sleeps == [60]
