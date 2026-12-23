from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fake_ai import FakeBackend, Item
from pydantic import BaseModel

from anki_flashcard_maker.ai.batch import (
    BATCH_SIZE,
    CallBudget,
    ResultBatch,
    TaskSpec,
    plan_payloads,
    run_batched,
)
from anki_flashcard_maker.ai.cache import JSON, AICache
from anki_flashcard_maker.ai.client import AIBatchFailed


class Echo(BaseModel):
    id: str
    value: str


class Echoes(ResultBatch):
    results: list[Echo]


def _validate(item: JSON, result: JSON) -> JSON | str:
    return result if result["value"] != "bad" else "bad value"


def _task(retries: int = 0) -> TaskSpec:
    return TaskSpec("echo", 1, "system", Echoes, _validate, retries)


def _ok(system: str, items: list[Item]) -> list[Item]:
    return [{"id": it["id"], "value": it["word"].upper()} for it in items]


def _items(n: int) -> list[JSON]:
    return [{"word": f"w{i}"} for i in range(n)]


@pytest.fixture
def cache(tmp_path: Path) -> Any:
    with AICache(tmp_path / "c.sqlite") as c:
        yield c


def test_batches_and_second_run_is_free(cache: AICache) -> None:
    items = _items(BATCH_SIZE + 5)
    backend = FakeBackend(_ok)
    out = run_batched(_task(), items, backend, cache, CallBudget(10))
    assert [len(c[1]) for c in backend.calls] == [BATCH_SIZE, 5]
    assert out.calls == 2 and out.hits == 0
    assert out.results[3] == {"value": "W3"}
    backend2 = FakeBackend(_ok)
    out2 = run_batched(_task(), items, backend2, cache, CallBudget(10))
    assert backend2.calls == [] and out2.hits == len(items)
    assert out2.results == out.results


def test_duplicate_items_are_sent_once(cache: AICache) -> None:
    backend = FakeBackend(_ok)
    out = run_batched(_task(), [{"word": "a"}, {"word": "a"}], backend, cache, CallBudget(1))
    assert len(backend.calls[0][1]) == 1
    assert out.results == {0: {"value": "A"}, 1: {"value": "A"}}


def test_cap_stops_calls_and_reports_capped(cache: AICache) -> None:
    items = _items(BATCH_SIZE * 2 + 1)
    backend = FakeBackend(_ok)
    budget = CallBudget(1)
    out = run_batched(_task(), items, backend, cache, budget)
    assert len(backend.calls) == 1 and budget.used == 1
    assert len(out.results) == BATCH_SIZE
    assert sorted(out.capped) == list(range(BATCH_SIZE, BATCH_SIZE * 2 + 1))
    assert out.failed == {}


def test_failed_batch_is_not_cached(cache: AICache) -> None:
    def boom(system: str, items: list[Item]) -> list[Item]:
        raise AIBatchFailed("stop reason refusal")

    out = run_batched(_task(), _items(2), FakeBackend(boom), cache, CallBudget(5))
    assert out.results == {}
    assert out.failed == {0: "API call failed (stop reason refusal)", 1: out.failed[1]}
    backend = FakeBackend(_ok)
    run_batched(_task(), _items(2), backend, cache, CallBudget(5))
    assert len(backend.calls) == 1  # asked again: nothing was cached


def test_missing_and_invalid_items_are_not_cached(cache: AICache) -> None:
    def partial(system: str, items: list[Item]) -> list[Item]:
        return [{"id": "1", "value": "bad"}, {"id": "99", "value": "stray"}]

    out = run_batched(_task(), _items(2), FakeBackend(partial), cache, CallBudget(5))
    assert out.failed == {0: "bad value", 1: "missing from the reply"}
    backend = FakeBackend(_ok)
    out = run_batched(_task(), _items(2), backend, cache, CallBudget(5))
    assert len(backend.calls[0][1]) == 2 and len(out.results) == 2


def test_retry_once_in_one_batch(cache: AICache) -> None:
    attempts: list[int] = []

    def flaky(system: str, items: list[Item]) -> list[Item]:
        attempts.append(len(items))
        first = len(attempts) == 1
        return [
            {"id": it["id"], "value": "bad" if first and it["word"] != "w0" else "ok"}
            for it in items
        ]

    out = run_batched(_task(retries=1), _items(3), FakeBackend(flaky), cache, CallBudget(5))
    assert attempts == [3, 2]  # the two failures retried together
    assert out.calls == 2 and out.failed == {}
    assert len(out.results) == 3
    backend = FakeBackend(_ok)
    run_batched(_task(retries=1), _items(3), backend, cache, CallBudget(5))
    assert backend.calls == []  # the retried results were cached


def test_item_failing_twice_is_reported(cache: AICache) -> None:
    def always_bad(system: str, items: list[Item]) -> list[Item]:
        return [{"id": it["id"], "value": "bad"} for it in items]

    backend = FakeBackend(always_bad)
    out = run_batched(_task(retries=1), _items(1), backend, cache, CallBudget(5))
    assert len(backend.calls) == 2
    assert out.failed == {0: "bad value"} and out.capped == []


def test_retry_skipped_at_cap(cache: AICache) -> None:
    def always_bad(system: str, items: list[Item]) -> list[Item]:
        return [{"id": it["id"], "value": "bad"} for it in items]

    backend = FakeBackend(always_bad)
    out = run_batched(_task(retries=1), _items(1), backend, cache, CallBudget(1))
    assert len(backend.calls) == 1
    assert out.capped == [0] and out.failed == {}


def test_plan_payloads(cache: AICache) -> None:
    run_batched(_task(), _items(1), FakeBackend(_ok), cache, CallBudget(1))
    hits, payloads = plan_payloads(_task(), "fake-model", _items(BATCH_SIZE + 2), cache)
    assert hits == 1
    assert len(payloads) == 2
    assert '"id": "1"' in payloads[0] and '"word": "w1"' in payloads[0]
