"""The web page's server on a real port, with a fake AI and the real Azure client over a fake
network. The AI is the real Anthropic library with a fake transport, so what it costs is counted."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import anthropic
import httpx2 as httpx
import pytest
import uvicorn
from fake_ai import Item, Responder, echo_lemma
from fake_tts import silent_mp3
from fake_world import http_error

from anki_flashcard_maker import usage
from anki_flashcard_maker.audio import client as azure_client
from anki_flashcard_maker.audio.synth import Pacer
from anki_flashcard_maker.usage import UsageLedger
from anki_flashcard_maker.web.jobs import Workshop
from anki_flashcard_maker.web.server import create_app, listen, server_for

# Anything that looks like these in a reply or a log is a leak.
AI_KEY = "sk-ant-SECRET-ai-key"
AZURE_KEY = "SECRETazurekey"
REAL_INIT = anthropic.Anthropic.__init__

TEXT = "Он находит. Мы делаем пять."  # three cards, none of them ambiguous: 4 words, 3 sentences


class WebWorld:
    def __init__(self, tmp_path: Path, db_path: Path) -> None:
        self.tmp, self.db = tmp_path, db_path
        self.folder = tmp_path / "web"
        self.audio, self.ai_cache = tmp_path / "audio", tmp_path / "ai.sqlite"
        self.log: list[str] = []
        self.printed: list[str] = []
        self.respond: Responder = echo_lemma
        self.ai_status = 200
        self.check_error: Exception | None = None
        self.clip_error: Exception | None = None
        self.fail_from = 1
        # While these are clear, the next AI call or clip waits.
        self.ai_gate, self.clip_gate = threading.Event(), threading.Event()
        self.ai_gate.set()
        self.clip_gate.set()
        self.clips_before_gate = 0
        self.server: uvicorn.Server | None = None
        self.port = self.wanted_port = 0
        self._thread: threading.Thread | None = None
        self.workshop: Workshop | None = None

    # The fake services

    def azure(self, request: urllib.request.Request) -> bytes:
        assert request.get_header("Ocp-apim-subscription-key") == AZURE_KEY
        if request.full_url.endswith("/voices/list"):
            self.log.append("voices")
            if self.check_error:
                raise self.check_error
            return b'[{"ShortName": "ru-RU-SvetlanaNeural"}]'
        self.log.append("clip")
        n = self.log.count("clip")
        if n > self.clips_before_gate:
            assert self.clip_gate.wait(20)
        if self.clip_error and n >= self.fail_from:
            raise self.clip_error
        assert isinstance(request.data, bytes)
        return silent_mp3(request.data.decode())

    def claude(self, request: httpx.Request) -> httpx.Response:
        self.log.append("ai")
        assert self.ai_gate.wait(20)
        if self.ai_status != 200:
            detail = {"type": "error", "error": {"type": "x", "message": f"bad key {AI_KEY}"}}
            return httpx.Response(self.ai_status, json=detail)
        body = json.loads(request.content)
        items: list[Item] = json.loads(body["messages"][0]["content"])
        text = json.dumps({"results": self.respond(body["system"], items)})
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1000, "output_tokens": 2000},
            },
        )

    # The server

    def start(self) -> None:
        sock = listen(self.wanted_port)
        self.port = sock.getsockname()[1]
        self.workshop = Workshop(
            self.folder,
            db=self.db,
            ai_cache=self.ai_cache,
            audio_cache=self.audio,
            tell=self.printed.append,
        )
        self.server = server_for(create_app(self.workshop, self.port))
        self._thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        self._thread.start()
        wait_for(lambda: self.server is not None and self.server.started)

    def stop(self) -> None:
        if self.server is not None and self._thread is not None:
            self.server.should_exit = True
            self._thread.join(15)
            assert not self._thread.is_alive()
            self.server = None

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}"

    def send(
        self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None
    ) -> tuple[int, dict[str, str], bytes]:
        """One request as the page itself would send it; `headers` replace its own, and an empty
        one leaves it out."""
        own = {"Host": f"localhost:{self.port}"}
        if method != "GET":
            own |= {"Origin": self.url, "Content-Type": "application/json"}
        own["Sec-Fetch-Site"] = "same-origin"
        own |= headers or {}
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        data = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        con.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in own.items():
            if value:
                con.putheader(name, value)
        if method != "GET":
            con.putheader("Content-Length", str(len(data)))
        con.endheaders(data if method != "GET" else None)
        reply = con.getresponse()
        result = reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()
        con.close()
        return result

    def api(self, path: str, body: Any = None, *, method: str = "POST") -> dict[str, Any]:
        _, _, data = self.send(method, path, body)
        reply: dict[str, Any] = json.loads(data)
        return reply

    def state(self) -> dict[str, Any]:
        return self.api("/api/state", method="GET")

    def job(self) -> dict[str, Any]:
        job: dict[str, Any] = self.state()["job"]
        return job

    def check(self, text: str = TEXT, name: str = "Russian") -> dict[str, Any]:
        return self.api("/api/check", {"text": text, "name": name})

    def make(self, text: str = TEXT, *, without: bool = False) -> dict[str, Any]:
        """Check and make, and wait for the end. Returns the job."""
        checked = self.check(text)
        assert "check" in checked, checked
        self.api("/api/make", {"check": checked["check"], "without_missing_sound": without})
        return self.finished()

    def finished(self) -> dict[str, Any]:
        wait_for(lambda: self.job()["state"] != "running")
        return self.job()

    def used(self) -> dict[str, int]:
        return {s: UsageLedger().used(s) for s in ("anthropic", "azure")}


def wait_for(ready: Callable[[], object], seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.02)


@contextmanager
def web_world(tmp_path: Path, db_path: Path, patch: pytest.MonkeyPatch) -> Iterator[WebWorld]:
    world = WebWorld(tmp_path, db_path)

    def init(self: anthropic.Anthropic, **kwargs: Any) -> None:
        http_client = httpx.Client(transport=httpx.MockTransport(world.claude))
        REAL_INIT(self, api_key=AI_KEY, http_client=http_client, **kwargs)

    patch.setattr(anthropic.Anthropic, "__init__", init)
    patch.setenv("ANTHROPIC_API_KEY", AI_KEY)
    patch.setenv("AZURE_SPEECH_KEY", AZURE_KEY)
    patch.setenv("AZURE_SPEECH_REGION", "westeurope")
    patch.setattr(azure_client, "_open", world.azure)
    patch.setattr(Pacer, "pause", lambda self, seconds: None)
    patch.setattr("anki_flashcard_maker.ai.batch.TRANSIENT_WAITS", (0.01, 0.01))
    world.start()
    yield world
    world.ai_gate.set()
    world.clip_gate.set()
    world.stop()


def set_limits(**limits: float) -> None:
    lines = "".join(f"{name} = {value}\n" for name, value in limits.items())
    usage.SETTINGS_PATH.write_text(f"[monthly_limits]\n{lines}", encoding="utf-8")


def can_connect(address: str, port: int) -> bool:
    try:
        with socket.create_connection((address, port), timeout=3):
            return True
    except OSError:
        return False


__all__ = ["AI_KEY", "AZURE_KEY", "TEXT", "WebWorld", "http_error", "set_limits", "wait_for"]
