"""The web page's server: who may use it, one deck at a time, and what it says when something goes
wrong (D48-D54, D59). What the page shows is in test_web_browser.py."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import urllib.error
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from web_world import (
    AI_KEY,
    AZURE_KEY,
    TEXT,
    WebWorld,
    can_connect,
    http_error,
    set_limits,
    wait_for,
    web_world,
)

from anki_flashcard_maker import usage
from anki_flashcard_maker.cli import build_parser, main
from anki_flashcard_maker.planning import MAX_TEXT_CHARS
from anki_flashcard_maker.web import messages, server


@pytest.fixture
def web(tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[WebWorld]:
    with web_world(tmp_path, db_path, monkeypatch) as world:
        yield world


# Only this computer, and only its own page


def test_it_listens_on_this_computer_only(web: WebWorld) -> None:
    """127.0.0.2 also reaches this computer, but only a server that listens on every address."""
    assert can_connect("127.0.0.1", web.port)
    assert not can_connect("127.0.0.2", web.port)
    with listening(0) as sock:
        assert sock.getsockname()[0] == "127.0.0.1"


def listening(port: int) -> socket.socket:
    from anki_flashcard_maker.web.server import listen

    return listen(port)


def test_the_address_cannot_be_changed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["web", "--host", "0.0.0.0"])
    assert "unrecognized arguments" in capsys.readouterr().err


EVIL = "https://evil.example"
FOREIGN: dict[str, dict[str, str]] = {
    "another site": {"Origin": EVIL, "Sec-Fetch-Site": "cross-site"},
    "another site, old browser": {"Origin": EVIL, "Sec-Fetch-Site": ""},
    "another program on this computer": {
        "Origin": "http://localhost:3000",
        "Sec-Fetch-Site": "same-site",
    },
    "no origin": {"Origin": ""},
    "a hidden origin": {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
    "a form": {"Content-Type": "application/x-www-form-urlencoded"},
    "plain text": {"Content-Type": "text/plain"},
    "a site's name pointed here": {"Host": "evil.example"},
    "that with our port": {"Host": "evil.example:{port}", "Origin": "http://evil.example:{port}"},
    "our name with another port": {"Host": "localhost:1"},
    "the network address": {"Host": "192.168.1.5:{port}"},
    "no host": {"Host": ""},
}


@pytest.mark.parametrize("path", ["/api/check", "/api/make", "/api/cancel", "/api/clear"])
@pytest.mark.parametrize("headers", FOREIGN.values(), ids=FOREIGN.keys())
def test_other_websites_cannot_make_it_do_anything(
    web: WebWorld, headers: dict[str, str], path: str
) -> None:
    check = web.check()["check"]
    headers = {k: v.format(port=web.port) for k, v in headers.items()}
    body = {"text": TEXT, "name": "x", "check": check, "without_missing_sound": False}
    try:
        status, _, reply = web.send("POST", path, body, headers)
    except ConnectionResetError:  # hung up on without reading any more, as there is no host
        assert headers == {"Host": ""}
    else:
        assert status in (400, 403) and b'"words"' not in reply
    assert web.job() is None and web.log == []


@pytest.mark.parametrize("path", ["/api/state", "/api/sound", "/api/deck/x"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Origin": EVIL, "Sec-Fetch-Site": ""},
        {"Host": "evil.example"},
    ],
)
def test_other_websites_cannot_read_anything(
    web: WebWorld, path: str, headers: dict[str, str]
) -> None:
    status, reply_headers, _ = web.send("GET", path, headers=headers)
    assert status == 403
    assert "access-control-allow-origin" not in reply_headers
    assert web.log == []


def test_both_addresses_work(web: WebWorld) -> None:
    for host in ("localhost", "127.0.0.1"):
        own = f"{host}:{web.port}"
        headers = {"Host": own, "Origin": f"http://{own}"}
        assert web.send("GET", "/", headers={"Host": own})[0] == 200
        status, _, _ = web.send("POST", "/api/check", {"text": TEXT, "name": ""}, headers)
        assert status == 200


def test_the_page_cannot_be_framed_or_run_other_scripts(web: WebWorld) -> None:
    for path in ("/", "/app.js", "/style.css", "/api/state"):
        status, headers, body = web.send("GET", path)
        policy = headers["content-security-policy"]
        assert status == 200
        assert "frame-ancestors 'none'" in policy and "default-src 'none'" in policy
        assert "unsafe" not in policy
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["cache-control"] == "no-store"
        assert "access-control-allow-origin" not in headers
        assert "server" not in headers
        if path == "/":
            assert not re.search(rb"https?://|<script>|style=| on\w+=", body)


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc", "/.env", "/../.env", "/api"])
def test_nothing_else_is_served(web: WebWorld, path: str) -> None:
    assert web.send("GET", path)[0] == 404


# No key in anything it sends or prints


def test_no_key_reaches_the_page_or_the_terminal(web: WebWorld) -> None:
    seen: list[bytes] = [web.send("GET", p)[2] for p in ("/", "/app.js", "/style.css")]

    def look() -> None:
        for path in ("/api/state", "/api/sound"):
            _, headers, body = web.send("GET", path)
            seen.append(body + repr(headers).encode())

    look()
    web.make()
    look()
    web.ai_cache.unlink()
    for status in (401, 400, 529):
        web.ai_status = status
        web.make()
        look()
    web.ai_status = 200
    for error in (http_error(401), RuntimeError(f"boom {AZURE_KEY} {AI_KEY}")):
        web.check_error = error
        web.make(TEXT + " Дом.")
        look()
    everything = b"".join(seen).decode() + "\n".join(web.printed)
    assert "boom" in "\n".join(web.printed)  # it is told, without the keys
    assert AI_KEY not in everything and AZURE_KEY not in everything
    assert "sk-ant" not in everything and "westeurope" not in b"".join(seen).decode()


def test_an_unexpected_error_is_answered_plainly_and_hides_the_key(
    web: WebWorld, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def broken() -> None:
        raise RuntimeError(f"boom {AZURE_KEY}")

    monkeypatch.setattr(web.workshop, "state", broken)
    status, headers, body = web.send("GET", "/api/state")
    assert status == 500 and "content-security-policy" in headers
    is_plain(json.loads(body)["problem"])
    captured = capfd.readouterr()
    assert "boom [hidden]" in web.printed[-1]
    assert AZURE_KEY not in body.decode() + captured.out + captured.err + "".join(web.printed)


def test_no_address_changes_a_limit(web: WebWorld) -> None:
    before = usage.load_limits()
    for path in ("/api/limits", "/api/settings", "/api/check", "/api/make"):
        body = {"text": TEXT, "name": "x", "monthly_limits": {"anthropic_usd": 5}, "calls": 999}
        web.send("POST", path, body)
    assert usage.load_limits() == before and not usage.SETTINGS_PATH.exists()


# Making a deck


def _open(data: bytes, tmp_path: Path) -> list[str]:
    path = tmp_path / "got.apkg"
    path.write_bytes(data)
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        return list(json.loads(z.read("media")).values())


def test_a_deck_from_start_to_finish(web: WebWorld, tmp_path: Path) -> None:
    job = web.make()
    assert job["state"] == "done"
    assert job["result"]["cards"] == 3 and job["result"]["left_out"] == []
    assert web.log[:2] == ["voices", "ai"] and web.log.count("clip") == 8
    status, headers, data = web.send("GET", f"/api/deck/{job['id']}")
    assert status == 200 and len(_open(data, tmp_path)) == 8
    assert 'filename="Russian.apkg"' in headers["content-disposition"]


def test_the_name_is_safe_as_a_file_name(web: WebWorld) -> None:
    checked = web.check(name='../Мой "deck": 1\n')
    web.api("/api/make", {"check": checked["check"], "without_missing_sound": False})
    job = web.finished()
    assert job["name"] == '../Мой "deck": 1'
    disposition = web.send("GET", f"/api/deck/{job['id']}")[1]["content-disposition"]
    assert "/" not in disposition.replace("%2F", "/") and "\n" not in disposition


def test_only_one_deck_at_a_time(web: WebWorld) -> None:
    web.ai_gate.clear()
    first, second = web.check(), web.check("Он находит.")
    a = web.api("/api/make", {"check": first["check"], "without_missing_sound": False})
    for check in (first, second):  # a double click, and another tab
        b = web.api("/api/make", {"check": check["check"], "without_missing_sound": False})
        assert b["problem"]["title"] == "A deck is already being made"
        assert b["job"]["id"] == a["job"]["id"]
    web.ai_gate.set()
    assert web.finished()["result"]["cards"] == 3
    assert web.log.count("ai") == 1


def test_an_old_check_is_not_enough(web: WebWorld) -> None:
    reply = web.api("/api/make", {"check": "made-up", "without_missing_sound": False})
    assert "needs checking again" in reply["problem"]["title"]
    assert web.job() is None and web.log == []


@pytest.mark.parametrize("value", ["true", 1, None, "yes"])
def test_going_without_sound_must_be_a_plain_yes(web: WebWorld, value: Any) -> None:
    check = web.check()["check"]
    status, _, _ = web.send("POST", "/api/make", {"check": check, "without_missing_sound": value})
    assert status == 400 and web.job() is None


# Progress, coming back, and cancelling


def test_progress_and_time_left_can_be_read_again(web: WebWorld) -> None:
    web.clips_before_gate = 3
    web.clip_gate.clear()
    check = web.check()["check"]
    web.api("/api/make", {"check": check, "without_missing_sound": False})
    wait_for(lambda: web.log.count("clip") == 4)
    job = web.job()
    assert (job["state"], job["stage"], job["done"], job["total"]) == ("running", "sound", 3, 8)
    assert web.job() == job  # nothing was lost by reading it, and no page has to stay open
    web.clip_gate.set()
    assert web.finished()["state"] == "done"


def test_cancel_stops_before_the_next_request_and_keeps_what_is_finished(web: WebWorld) -> None:
    web.clips_before_gate = 2
    web.clip_gate.clear()
    web.api("/api/make", {"check": web.check()["check"], "without_missing_sound": False})
    wait_for(lambda: web.log.count("clip") == 3)
    assert web.api("/api/cancel")["job"]["stopping"] is True
    web.clip_gate.set()
    job = web.finished()
    assert job["state"] == "cancelled" and job["result"] is None
    assert web.log.count("clip") == 3  # the one on its way, and no more
    assert len(list(web.audio.glob("*.mp3"))) == 3
    assert not list(web.folder.glob("*.apkg"))
    used = web.used()
    assert used["azure"] > 0 and used["anthropic"] > 0  # what was sent stays counted
    web.log.clear()
    assert web.make()["state"] == "done"
    assert "ai" not in web.log and web.log.count("clip") == 5


def test_cancel_while_the_ai_is_writing(web: WebWorld) -> None:
    web.ai_gate.clear()
    web.api("/api/make", {"check": web.check()["check"], "without_missing_sound": False})
    wait_for(lambda: "ai" in web.log)
    web.api("/api/cancel")
    web.ai_gate.set()
    assert web.finished()["state"] == "cancelled"
    assert "clip" not in web.log
    web.log.clear()
    assert web.make()["state"] == "done"
    assert "ai" not in web.log  # the sentences that were on their way were kept


def test_cancel_during_a_long_wait_is_quick(web: WebWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    from anki_flashcard_maker.audio.synth import Pacer

    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: self._sleep(seconds))
    web.clip_error = http_error(429)  # asks for a minute's break
    web.api("/api/make", {"check": web.check()["check"], "without_missing_sound": False})
    wait_for(lambda: web.job()["waiting"])
    web.api("/api/cancel")
    wait_for(lambda: web.job()["state"] == "cancelled", 3)


def test_the_app_stopping_mid_deck_is_said_when_it_is_back(web: WebWorld) -> None:
    web.clips_before_gate = 2
    web.clip_gate.clear()
    web.api("/api/make", {"check": web.check()["check"], "without_missing_sound": False})
    wait_for(lambda: web.log.count("clip") == 3)
    assert web.server is not None
    web.server.should_exit = True
    wait_for(lambda: web.workshop._watcher.stop.is_set())  # type: ignore[union-attr]
    web.clip_gate.set()
    web.stop()
    web.start()
    job = web.job()
    assert job["state"] == "failed" and "wasn't finished" in job["problem"]["title"]
    assert job["text"] == TEXT  # so it can be made again without pasting
    assert web.make()["state"] == "done"


def test_a_finished_deck_is_still_there_after_a_restart(web: WebWorld, tmp_path: Path) -> None:
    job = web.make()
    web.stop()
    web.start()
    assert web.job() == job
    assert _open(web.send("GET", f"/api/deck/{job['id']}")[2], tmp_path)


def test_a_second_copy_of_the_app_does_not_start(
    web: WebWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    """On the same port, or on another: two would make two decks at a time."""
    from anki_flashcard_maker.web.jobs import AlreadyRunning, Workshop

    with pytest.raises(AlreadyRunning):
        Workshop(web.folder)
    assert main(["web", "--port", str(web.port), "--db", str(web.db), "--no-browser"]) == 1
    assert "already" in capsys.readouterr().err


def test_starting_without_the_dictionary_says_what_to_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["web", "--db", str(tmp_path / "none.sqlite"), "--no-browser"]) == 1
    assert "build-db" in capsys.readouterr().err


# When something goes wrong


NEXT_STEPS = re.compile(r"\b(Paste|Press|Wait|Try|Choose|You can|Ask|Run|Make|Open|Shorten)\b")
# Words nobody but a programmer uses.
JARGON = re.compile(
    r"\b(API|HTTP|AI|Azure|Anthropic|cache\w*|token\w*|server|database|request\w*|error|null|JSON|"
    r"exception|clip\w*|lemma\w*|quota|SQL\w*|(?<!,)[45]\d\d|--\w+|ledger|key|folder|timeout)\b",
    re.IGNORECASE,
)


def is_plain(problem: dict[str, Any]) -> None:
    words = f"{problem['title']}. {problem['text']}"
    assert not JARGON.search(words), words
    assert NEXT_STEPS.search(problem["text"]), words
    assert len(problem["title"]) < 70 and len(problem["text"]) < 400


def test_every_message_is_plain_and_says_what_to_do() -> None:
    found = messages.every_message()
    assert len(found) >= 15
    for message in found:
        is_plain(message.as_json())
        assert "never cost" not in message.text  # the limits allow up to a dollar a month


def _limit(service: str) -> Callable[[WebWorld], None]:
    def set_up(web: WebWorld) -> None:
        real = web.respond

        def respond(system: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            set_limits(**{service: 0})  # reached by something else, after the check
            return real(system, items)

        web.respond = respond

    return set_up


def _ai(status: int) -> Callable[[WebWorld], None]:
    def set_up(web: WebWorld) -> None:
        web.ai_status = status

    return set_up


def _azure(error: Exception) -> Callable[[WebWorld], None]:
    def set_up(web: WebWorld) -> None:
        web.check_error = error

    return set_up


def _clips(error: Exception, fail_from: int) -> Callable[[WebWorld], None]:
    def set_up(web: WebWorld) -> None:
        web.clip_error, web.fail_from = error, fail_from

    return set_up


def _bad_sentences(web: WebWorld) -> None:
    web.respond = lambda system, items: [{"id": it["id"], "ru": "Да.", "en": "x"} for it in items]


def _crash(web: WebWorld) -> None:
    web.clip_error = RuntimeError("a bug")


def _no_dictionary(web: WebWorld) -> None:
    assert web.workshop is not None
    web.workshop._db = web.tmp / "gone.sqlite"


def _damaged_record(web: WebWorld) -> None:
    usage.USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    usage.USAGE_PATH.write_bytes(b"junk" * 100)


# What goes wrong, words from the title, and whether going without the sound would help.
WRONG: dict[str, tuple[Callable[[WebWorld], None], str, bool]] = {
    "ai down": (_ai(529), "Sentences can't be written", False),
    "ai refuses the key": (_ai(401), "Sentences can't be written", False),
    "ai says no": (_ai(400), "Sentences can't be written", False),
    "sound limit": (_limit("azure_characters"), "limit has been reached", True),
    "azure switched off": (_azure(http_error(403)), "Sound isn't working", True),
    "azure key expired": (_azure(http_error(401)), "Sound isn't working", True),
    "azure unreachable": (_azure(urllib.error.URLError("down")), "Sound isn't working", True),
    "azure stops halfway": (_clips(http_error(403), 3), "Sound isn't working", True),
    "one clip fails": (_clips(http_error(400), 7), "Some of the sound", True),
    "no valid sentence": (_bad_sentences, "None of the sentences", False),
    "a bug": (_crash, "Something went wrong", False),
    "no dictionary": (_no_dictionary, "needs setting up", False),
    "usage record damaged": (_damaged_record, "can't tell how much", False),
}


@pytest.mark.parametrize("name", WRONG)
def test_what_goes_wrong_while_making_is_explained(web: WebWorld, name: str) -> None:
    set_up, title, without = WRONG[name]
    check = web.check()["check"]
    set_up(web)
    web.api("/api/make", {"check": check, "without_missing_sound": False})
    job = web.finished()
    assert job["state"] == "failed" and job["result"] is None
    problem = job["problem"]
    assert title in problem["title"]
    assert problem["without_sound"] is without
    is_plain(problem)
    assert job["text"] == TEXT
    assert not list(web.folder.glob("*.apkg"))
    assert web.send("GET", f"/api/deck/{job['id']}")[0] == 404


def test_the_monthly_limit_is_explained_with_the_day_it_ends(
    web: WebWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    monkeypatch.setattr(usage, "_now", lambda: datetime(2027, 1, 20, tzinfo=UTC))
    check = web.check()["check"]
    set_limits(anthropic_usd=0)
    problem = web.check()["problem"]
    assert "You can make more decks from 1 February" in problem["text"]
    web.api("/api/make", {"check": check, "without_missing_sound": False})
    assert web.finished()["problem"]["text"] == problem["text"]
    assert "ai" not in web.log


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("", "nothing to check"),
        ("Hello there", "any Russian words"),
        ("я и ты", "only has very common words"),
        ("абырвалгус", "dictionary"),
        ("Он находит. " * 400, "too long"),
        ("ы" * 300_000, "too long"),
    ],
)
def test_what_is_wrong_with_a_text_is_explained(web: WebWorld, text: str, title: str) -> None:
    problem = web.check(text)["problem"]
    assert title in problem["title"]
    is_plain(problem)


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b'{"text": 5}', b"\xff\xfe", b'{"text": "x"}'])
def test_a_damaged_request_gets_a_plain_answer(web: WebWorld, body: bytes) -> None:
    for path in ("/api/check", "/api/make"):
        status, _, reply = web.send("POST", path, body or b" ")
        assert status == 400
        is_plain(json.loads(reply)["problem"])


def test_a_deck_without_the_missing_sound(web: WebWorld, tmp_path: Path) -> None:
    web.clip_error, web.fail_from = http_error(403), 3
    job = web.make()
    assert job["problem"]["without_sound"]
    # The same check is enough: the user has seen what it could use.
    web.fail_from = 0
    job = web.make(without=True)
    assert job["state"] == "done"
    assert sorted(job["result"]["missing_sound"]) == ["де́лать", "находи́ть", "пять"]
    assert len(_open(web.send("GET", f"/api/deck/{job['id']}")[2], tmp_path)) == 2


def test_a_voice_that_does_not_exist_cannot_be_got_round(
    web: WebWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AZURE_SPEECH_VOICE", "ru-RU-NobodyNeural")
    job = web.make(without=True)
    assert job["state"] == "failed" and job["problem"]["without_sound"] is False
    assert "ai" not in web.log


def test_the_summary_names_what_is_missing(web: WebWorld) -> None:
    from fake_ai import echo_lemma

    def bad_for_one(system: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = echo_lemma(system, items)
        for item, answer in zip(items, out, strict=True):
            if item["lemma"] == "делать":
                answer["ru"] = "Да."
        return out

    web.respond = bad_for_one
    result = web.make(TEXT + " Абырвалгус.")["result"]
    assert result["left_out"] == ["делать"] and result["not_found"] == ["абырвалгус"]
    assert result["cards"] == 2 and result["missing_sound"] == []


def test_whether_sound_works_is_asked_once_in_a_while(web: WebWorld) -> None:
    for _ in range(3):
        assert web.api("/api/sound", method="GET") == {"working": True}
    assert web.log == ["voices"]
    assert web.used() == {"anthropic": 0, "azure": 0}


# The program itself


def test_the_page_and_the_app_agree_on_the_longest_text(web: WebWorld) -> None:
    script = web.send("GET", "/app.js")[2].decode()
    assert f"const MOST_CHARACTERS = {MAX_TEXT_CHARS};" in script


def test_in_wsl_the_windows_browser_is_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: "Linux 5.15-microsoft-standard-WSL2")
    monkeypatch.setattr(server.subprocess, "run", lambda command, **k: ran.append(command))
    monkeypatch.setattr(server.webbrowser, "open", lambda url: pytest.fail("opened in Linux"))
    server.open_browser("http://localhost:8765")
    # Windows takes a moment to notice a new address, and would open it to "can't connect".
    assert ran[0][0].endswith("curl.exe") and "--retry-connrefused" in ran[0]
    assert ran[1][0].endswith("cmd.exe")
    assert ran[1][1:] == ["/c", "start", "", "http://localhost:8765"]


def test_the_real_command(tmp_path: Path, db_path: Path) -> None:
    """Started as the owner does, in its own process, and stopped with Ctrl-C."""
    import os
    import signal
    import urllib.request

    with listening(0) as sock:
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if "KEY" not in k and "AZURE" not in k}
    env["HOME"] = str(tmp_path)
    command = [sys.executable, "-m", "anki_flashcard_maker.cli", "web", "--no-browser"]
    with subprocess.Popen(
        [*command, "--port", str(port), "--db", str(db_path)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as run:
        try:
            wait_for(lambda: can_connect("127.0.0.1", port) or run.poll() is not None)
            assert not can_connect("127.0.0.2", port)
            with urllib.request.urlopen(f"http://localhost:{port}/") as reply:
                assert b"<title>" in reply.read()
        finally:
            run.send_signal(signal.SIGINT)
            output, _ = run.communicate(timeout=20)
    assert f"http://localhost:{port}" in output and "Traceback" not in output
