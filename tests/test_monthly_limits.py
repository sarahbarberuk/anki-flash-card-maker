"""The monthly spending limits (D50, D55): the real clients and commands over a fake network.

The Anthropic tests use the real library with a fake transport underneath, so its own retries
would be seen."""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any

import anthropic
import httpx2 as httpx
import pytest
from fake_ai import echo_lemma
from fake_tts import silent_mp3
from pydantic import BaseModel

from anki_flashcard_maker import usage
from anki_flashcard_maker.ai.client import AIBatchFailed, AnthropicBackend
from anki_flashcard_maker.ai.pricing import cost
from anki_flashcard_maker.audio import client as azure_client
from anki_flashcard_maker.audio.client import AzureBackend
from anki_flashcard_maker.audio.synth import Pacer
from anki_flashcard_maker.cli import main
from anki_flashcard_maker.usage import MonthlyLimitReached, SpendingError, UsageLedger

REAL_INIT = anthropic.Anthropic.__init__  # taken before conftest's no_real_api replaces it
OLD_DECK = b"the deck from last time"
SSML = '<speak><voice name="ru-RU-SvetlanaNeural">{}</voice></speak>'


class Out(BaseModel):
    results: list[str]


def _limits(**limits: object) -> None:
    lines = "".join(f"{name} = {value}\n" for name, value in limits.items())
    usage.SETTINGS_PATH.write_text(f"[monthly_limits]\n{lines}", encoding="utf-8")


class Azure:
    """Fake network for the real AzureBackend. `errors` are raised first, in order."""

    def __init__(self) -> None:
        self.bodies: list[str] = []
        self.errors: list[BaseException] = []

    @property
    def chars(self) -> int:
        return sum(map(len, self.bodies))

    def open(self, request: urllib.request.Request) -> bytes:
        if request.full_url.endswith("/voices/list"):
            return b'[{"ShortName": "ru-RU-SvetlanaNeural"}]'
        assert isinstance(request.data, bytes)
        body = request.data.decode().split('Neural">', 1)[1].split("</voice>")[0]
        self.bodies.append(body)
        if self.errors:
            raise self.errors.pop(0)
        return silent_mp3(body)


@pytest.fixture
def azure(monkeypatch: pytest.MonkeyPatch) -> Azure:
    fake = Azure()
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")
    monkeypatch.setattr(azure_client, "_open", fake.open)
    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: None)
    return fake


class Claude:
    """Fake network for the real Anthropic library. `replies` come first, then good answers."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.replies: list[httpx.Response | BaseException] = []
        self.always: Callable[[], httpx.Response | BaseException] | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        reply = self.replies.pop(0) if self.replies else self.always() if self.always else None
        if isinstance(reply, BaseException):
            raise reply
        if reply is not None:
            return reply
        items = json.loads(body["messages"][0]["content"])
        results = echo_lemma(body["system"], items) if items else ["a"]
        return message(json.dumps({"results": results}))


def message(text: str, stop: str = "end_turn", inp: int = 1000, out: int = 2000) -> httpx.Response:
    content = [{"type": "text", "text": text}]
    tokens = {"input_tokens": inp, "output_tokens": out}
    return httpx.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": content,
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": tokens,
        },
    )


def error(status: int) -> httpx.Response:
    return httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": "x"}})


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Claude:
    fake = Claude()

    def init(self: anthropic.Anthropic, **kwargs: Any) -> None:
        http = httpx.Client(transport=httpx.MockTransport(fake.handle))
        REAL_INIT(self, api_key="k", http_client=http, **kwargs)

    monkeypatch.setattr(anthropic.Anthropic, "__init__", init)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    return fake


@pytest.fixture
def deck(tmp_path: Path, db_path: Path) -> Callable[..., int]:
    """The `deck` command, writing over an existing out.apkg."""
    (tmp_path / "out.apkg").write_bytes(OLD_DECK)

    def run(text: str, *extra: str) -> int:
        (tmp_path / "t.txt").write_text(text, encoding="utf-8")
        args = ["deck", str(tmp_path / "t.txt"), "-o", str(tmp_path / "out.apkg")]
        args += ["--db", str(db_path), "--ai-cache", str(tmp_path / "ai.sqlite")]
        return main([*args, "--audio-cache", str(tmp_path / "audio"), *extra])

    return run


# On by default, exactly


@pytest.mark.parametrize(("service", "limit"), [("azure", 400_000), ("anthropic", 1_000_000)])
def test_default_limits(service: str, limit: int) -> None:
    """400,000 characters, and 1,000,000 millionths of a dollar. Up to the limit, never past it."""
    ledger = UsageLedger()
    ledger.reserve(service, limit - 1)
    with pytest.raises(MonthlyLimitReached):
        ledger.reserve(service, 2)
    ledger.reserve(service, 1)
    assert UsageLedger().used(service) == limit  # a new run sees it too
    with pytest.raises(MonthlyLimitReached):
        UsageLedger().reserve(service, 1)


def test_each_service_and_month_has_its_own_total(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(anthropic_usd=0.00001, azure_characters=10)
    monkeypatch.setattr(usage, "_now", lambda: datetime(2027, 1, 31, 23, 59, 59, tzinfo=UTC))
    UsageLedger().reserve("azure", 10)
    UsageLedger().reserve("anthropic", 10)
    with pytest.raises(MonthlyLimitReached, match="1 February"):
        UsageLedger().reserve("azure", 1)
    monkeypatch.setattr(usage, "_now", lambda: datetime(2027, 2, 1, tzinfo=UTC))
    UsageLedger().reserve("azure", 10)
    monkeypatch.setattr(usage, "_now", lambda: datetime(2027, 12, 5, tzinfo=UTC))
    UsageLedger().reserve("azure", 10)
    with pytest.raises(MonthlyLimitReached, match="1 January"):
        UsageLedger().reserve("azure", 1)


# The command line obeys them


def test_deck_stops_at_the_azure_limit(
    azure: Azure, deck: Callable[..., int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _limits(azure_characters=120)  # room for two of the four words
    assert deck("Он находит замок.", "--no-ai") == 1
    assert len(azure.bodies) == 2 and azure.chars <= 120
    assert (tmp_path / "out.apkg").read_bytes() == OLD_DECK
    err = capsys.readouterr().err
    assert "error: this month's Azure limit" in err and "120" in err
    assert deck("Он находит замок.", "--no-ai") == 1  # the next run is held to the same total
    assert len(azure.bodies) == 2
    _limits(azure_characters=400)  # raised: the finished clips were kept
    assert deck("Он находит замок.", "--no-ai") == 0
    assert len(azure.bodies) == 4


def test_audio_sample_stops_at_the_azure_limit(
    azure: Azure, db_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _limits(azure_characters=60)
    args = ["audio-sample", "замок", "--db", str(db_path), "--out", str(tmp_path / "out")]
    assert main([*args, "--audio-cache", str(tmp_path / "cache")]) == 1
    assert 0 < azure.chars <= 60
    assert "this month's Azure limit" in capsys.readouterr().err


def test_deck_stops_at_the_anthropic_limit(
    claude: Claude, deck: Callable[..., int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _limits(anthropic_usd=0.0085)  # room for one call at its dearest, but not after it
    assert deck("Он находит замок.", "--no-audio") == 1
    assert len(claude.requests) == 1
    assert (tmp_path / "out.apkg").read_bytes() == OLD_DECK
    assert "error: this month's Anthropic limit" in capsys.readouterr().err


def test_nothing_is_sent_if_one_call_could_pass_the_limit(
    claude: Claude, deck: Callable[..., int]
) -> None:
    _limits(anthropic_usd=0.005)  # less than the longest reply could cost
    assert deck("Он находит замок.", "--no-audio") == 1
    assert claude.requests == []


# What is counted


def test_a_reply_counts_at_its_real_cost(claude: Claude) -> None:
    AnthropicBackend().complete("sys", "[]", Out)
    # 1,000 tokens in at $0.10 and 2,000 out at $0.50 per million
    assert UsageLedger().used("anthropic") == 100 + 1000


def test_the_most_a_call_could_cost_is_recorded_before_it_is_sent(
    claude: Claude, azure: Azure
) -> None:
    seen: list[int] = []

    def look(service: str) -> BaseException:
        seen.append(UsageLedger().used(service))
        return KeyboardInterrupt()  # as if the program were killed mid-call

    text = "ж" * 3000
    claude.always = lambda: look("anthropic")
    with pytest.raises(KeyboardInterrupt):
        AnthropicBackend().complete("sys", text, Out)
    sent = claude.requests[0]
    # A token is at least one byte, and Russian letters are two each.
    dearest = 6000 * 0.1 + sent["max_tokens"] * 0.5
    assert seen[0] >= dearest
    assert UsageLedger().used("anthropic") == seen[0]

    azure.errors = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        AzureBackend().synthesize(SSML.format("слово"))
    assert UsageLedger().used("azure") == 5


FAILURES: list[Callable[[], httpx.Response | BaseException]] = [
    lambda: error(400),
    lambda: error(429),
    lambda: error(500),
    lambda: error(529),
    lambda: httpx.ConnectError("down"),
    lambda: httpx.ReadTimeout("slow"),
    lambda: message('{"results": ["a', stop="max_tokens"),
]


@pytest.mark.parametrize("failure", FAILURES)
def test_failed_calls_count_in_full(claude: Claude, failure: Callable[[], Any]) -> None:
    """Whether a failed call was charged can't be known, so it is counted as if it was."""
    claude.always = failure
    for calls in (1, 2):
        with pytest.raises(AIBatchFailed):
            AnthropicBackend().complete("sys", "[]", Out)
        assert len(claude.requests) == calls  # the library sent nothing by itself
        assert UsageLedger().used("anthropic") >= calls * 16000 * 0.5


@pytest.mark.parametrize("failure", [f for f in FAILURES if f is not FAILURES[0]])
def test_the_call_cap_counts_every_request(
    claude: Claude, deck: Callable[..., int], failure: Callable[[], Any]
) -> None:
    claude.always = failure
    assert deck("Он находит замок.", "--no-audio", "--max-api-calls", "4") == 0
    assert len(claude.requests) <= 4
    assert UsageLedger().used("anthropic") >= len(claude.requests) * 16000 * 0.5


def test_waits_asked_for_are_kept_short(
    claude: Claude, deck: Callable[..., int], monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    claude.replies = [error(429), error(429)]
    claude.replies[0].headers["retry-after"] = "7"  # type: ignore[union-attr]
    claude.replies[1].headers["retry-after"] = "86400"  # type: ignore[union-attr]
    assert deck("Он находит замок.", "--no-audio") == 0
    assert sleeps == [7, 60]


def test_price_of_a_very_long_prompt() -> None:
    """Over 100,000 tokens in, Haiku 5.5 costs $0.50 in and $2.50 out per million."""
    assert cost("claude-haiku-5-5", 100_000, 1000) == 10_000 + 500
    assert cost("claude-haiku-5-5", 100_010, 1000) == 50_005 + 2500


def test_a_passing_problem_is_retried(claude: Claude, deck: Callable[..., int]) -> None:
    """The library's retries are replaced, not lost."""
    claude.replies = [error(529), httpx.ConnectError("down")]
    assert deck("Он находит замок.", "--no-audio") == 0
    assert len(claude.requests) == 4  # two failures, the readings, the sentences


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "", Message(), io.BytesIO())


@pytest.mark.parametrize("code", [400, 429, 503, None])
def test_failed_and_retried_azure_calls_count(
    azure: Azure, deck: Callable[..., int], code: int | None
) -> None:
    azure.errors = [_http_error(code) if code else urllib.error.URLError("down")]
    deck("Он находит.", "--no-ai")
    assert len(azure.bodies) >= 1
    assert UsageLedger().used("azure") == azure.chars


# If in doubt, nothing is sent


def _garbage(path: Path) -> None:
    path.write_bytes(b"not a database" * 100)


def _empty(path: Path) -> None:
    path.write_bytes(b"")


def _cut_short(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:5000])


def _overwritten_page(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:4096] + b"\xff" * (len(data) - 4096))


def _no_table(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("DROP TABLE usage")
    con.commit()
    con.close()


def _unreadable(path: Path) -> None:
    path.chmod(0)


def _read_only(path: Path) -> None:
    path.chmod(0o400)


def _directory(path: Path) -> None:
    path.unlink()
    path.mkdir()


DAMAGE = [
    _garbage,
    _empty,
    _cut_short,
    _overwritten_page,
    _no_table,
    _unreadable,
    _read_only,
    _directory,
]


@pytest.mark.parametrize("damage", DAMAGE)
def test_damaged_record_sends_nothing(
    azure: Azure,
    claude: Claude,
    deck: Callable[..., int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    damage: Callable[[Path], None],
) -> None:
    UsageLedger().reserve("azure", 5)
    usage.USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    damage(usage.USAGE_PATH)
    for flag in ("--no-ai", "--no-audio"):
        assert deck("Он находит замок.", flag) == 1
        assert "usage record" in capsys.readouterr().err
    assert azure.bodies == [] and claude.requests == []
    assert (tmp_path / "out.apkg").read_bytes() == OLD_DECK


@pytest.mark.parametrize(
    "text",
    [
        "[monthly_limits",
        "[monthly_limits]\nazure_characters = -1\nanthropic_usd = -1",
        '[monthly_limits]\nazure_characters = "lots"\nanthropic_usd = "lots"',
        "[monthly_limits]\nazure_characters = inf\nanthropic_usd = inf",
        "[monthly_limits]\nazure_characters = nan\nanthropic_usd = nan",
        "[monthly_limits]\nazure_characters = true\nanthropic_usd = true",
        "[monthly_limits]\nazure_charcters = 5",  # a misspelt limit must not mean the default
        "[monthly_limit]\nazure_characters = 5",
    ],
)
def test_bad_settings_send_nothing(
    azure: Azure,
    claude: Claude,
    deck: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    text: str,
) -> None:
    usage.SETTINGS_PATH.write_text(text, encoding="utf-8")
    for flag in ("--no-ai", "--no-audio"):
        assert deck("Он находит замок.", flag) == 1
        assert "settings.toml" in capsys.readouterr().err
    assert azure.bodies == [] and claude.requests == []


def test_a_model_with_no_known_price_is_not_used(claude: Claude) -> None:
    with pytest.raises(SpendingError, match="price"):
        AnthropicBackend("claude-future-9").complete("sys", "[]", Out)
    assert claude.requests == []


# Two runs at once


def test_simultaneous_runs_share_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Eight at once, each pausing between reading the total and adding to it."""
    _limits(azure_characters=30)
    start = threading.Barrier(8)
    real_used = UsageLedger._used

    def slow_used(self: UsageLedger, *args: Any) -> int:
        total = real_used(self, *args)
        time.sleep(0.05)
        return total

    monkeypatch.setattr(UsageLedger, "_used", slow_used)

    def one_run(_: int) -> bool:
        start.wait()
        try:
            UsageLedger().reserve("azure", 10)
        except MonthlyLimitReached:
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(one_run, range(8))) == 3
    assert UsageLedger().used("azure") == 30


RUN = """
import sys
from pathlib import Path
from anki_flashcard_maker import usage
from anki_flashcard_maker.audio import client
usage.USAGE_PATH, usage.SETTINGS_PATH = Path(sys.argv[1]), Path(sys.argv[2])
client._open = lambda request: b"x"
print("ready", flush=True)
sys.stdin.readline()
backend, sent = client.AzureBackend(), 0
try:
    while True:
        backend.synthesize('<speak><voice name="v">1234567</voice></speak>')
        sent += 7
except usage.MonthlyLimitReached:
    print(sent)
"""


@pytest.fixture
def processes(azure: Azure) -> Iterator[list[subprocess.Popen[str]]]:
    _limits(azure_characters=1000)
    command = [sys.executable, "-c", RUN, str(usage.USAGE_PATH), str(usage.SETTINGS_PATH)]
    pipe = subprocess.PIPE
    runs = [
        subprocess.Popen(command, stdin=pipe, stdout=pipe, stderr=pipe, text=True) for _ in range(4)
    ]
    yield runs
    for run in runs:
        run.kill()
        run.wait()


def test_separate_programs_share_the_limit(processes: list[subprocess.Popen[str]]) -> None:
    """Four real processes start together with no record yet, and send until they are stopped."""
    for run in processes:
        assert run.stdout is not None and run.stdout.readline() == "ready\n"
    for run in processes:
        assert run.stdin is not None
        run.stdin.write("\n")
        run.stdin.flush()
    results = [run.communicate(timeout=20) for run in processes]
    assert [err for _, err in results] == [""] * 4
    sent = [int(out) for out, _ in results]
    assert sum(sent) == 994  # 142 clips of 7; one more would pass 1,000
    assert UsageLedger().used("azure") == 994


# What the user sees


def test_usage_is_shown_and_a_dry_run_records_nothing(
    azure: Azure, claude: Claude, deck: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert deck("Он находит замок.", "--dry-run") == 0
    assert "This month so far: Anthropic $0.0000 of $1.00; Azure 0 of 400,000 characters" in (
        capsys.readouterr().out
    )
    assert not usage.USAGE_PATH.exists()
    assert deck("Он находит замок.") == 0
    out = capsys.readouterr().out
    assert f"Anthropic $0.0022 of $1.00; Azure {azure.chars} of 400,000 characters" in out
