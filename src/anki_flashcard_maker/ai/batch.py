"""Batch items into as few API calls as possible, with a cache and a call cap (D34).

Each task sends a JSON list of items, each with a short id, and gets back
`{"results": [{"id": ..., ...}]}`. Results are matched to items by id, validated, and
only valid ones are cached. Invalid or missing items can be retried within the same run;
every call, retries included, counts against the run's `CallBudget`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from anki_flashcard_maker.ai.cache import JSON, AICache, cache_key
from anki_flashcard_maker.ai.client import AIBackend, AIBatchFailed, AITransientError

BATCH_SIZE = 50
# Waits before sending a call again after a passing problem; Retry-After can make one longer.
TRANSIENT_WAITS = (1.0, 4.0)
MAX_WAIT_SECONDS = 60.0

# Given an item and its raw result (without the id), return the result to keep
# (possibly cleaned up) or a reason string if it is not usable.
Validator = Callable[[JSON, JSON], JSON | str]


class ResultBatch(BaseModel):
    """Base for response schemas: `results` is a list of models with an `id` field."""


@dataclass(frozen=True, slots=True)
class TaskSpec:
    name: str
    prompt_version: int
    system: str
    schema: type[ResultBatch]
    validate: Validator
    retries: int = 0


@dataclass(slots=True)
class CallBudget:
    """The hard cap on API calls for one run (`--max-api-calls`)."""

    max_calls: int
    used: int = 0
    # How to wait before trying again; None is `time.sleep`.
    pause: Callable[[float], None] | None = None

    def take(self) -> bool:
        if self.used >= self.max_calls:
            return False
        self.used += 1
        return True

    @property
    def remaining(self) -> int:
        return max(0, self.max_calls - self.used)


@dataclass(slots=True)
class BatchOutcome:
    """Results by item index, plus what happened to the rest."""

    results: dict[int, JSON] = field(default_factory=dict)
    hits: int = 0
    calls: int = 0
    capped: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)
    # Why a call gave nothing, if some items were never answered because of it.
    call_error: str | None = None


def build_payload(items: Sequence[JSON]) -> str:
    """The user message: the items as a JSON list, ids "1", "2", … in order."""
    numbered = [{"id": str(n), **item} for n, item in enumerate(items, start=1)]
    return json.dumps(numbered, ensure_ascii=False, indent=1)


def _unique_misses(
    task: TaskSpec, model: str, items: Sequence[JSON], cache: AICache, outcome: BatchOutcome
) -> tuple[list[str], dict[str, list[int]]]:
    """Fill cache hits into `outcome`; return the missing keys in order and their item indexes."""
    keys = [cache_key(task.name, task.prompt_version, model, item) for item in items]
    misses: dict[str, list[int]] = {}
    for i, key in enumerate(keys):
        cached = cache.get(key)
        if cached is not None:
            outcome.results[i] = cached
            outcome.hits += 1
        else:
            misses.setdefault(key, []).append(i)
    return list(misses), misses


def plan_payloads(
    task: TaskSpec, model: str, items: Sequence[JSON], cache: AICache
) -> tuple[int, list[str]]:
    """For --dry-run: the number of cache hits and the payload of each first-attempt call."""
    outcome = BatchOutcome()
    keys, indexes = _unique_misses(task, model, items, cache, outcome)
    payloads = [
        build_payload([items[indexes[k][0]] for k in chunk_keys])
        for chunk_keys in (keys[i : i + BATCH_SIZE] for i in range(0, len(keys), BATCH_SIZE))
    ]
    return outcome.hits, payloads


def run_batched(
    task: TaskSpec,
    items: Sequence[JSON],
    backend: AIBackend,
    cache: AICache,
    budget: CallBudget,
) -> BatchOutcome:
    outcome = BatchOutcome()
    keys, indexes = _unique_misses(task, backend.model, items, cache, outcome)
    item_for = {k: items[idx[0]] for k, idx in indexes.items()}
    reasons: dict[str, str] = {}
    call_errors: dict[str, str] = {}
    capped: list[str] = []
    pending = keys
    for _attempt in range(task.retries + 1):
        if not pending:
            break
        retry: list[str] = []
        chunks = [pending[i : i + BATCH_SIZE] for i in range(0, len(pending), BATCH_SIZE)]
        for n, chunk in enumerate(chunks):
            if not budget.take():
                for rest in chunks[n:]:
                    capped.extend(rest)
                break
            outcome.calls += 1
            try:
                retry.extend(
                    _call(task, backend, cache, budget, chunk, item_for, outcome, indexes, reasons)
                )
            except AIBatchFailed as err:
                for key in chunk:
                    reasons[key] = f"API call failed ({err})"
                    call_errors[key] = str(err)
                retry.extend(chunk)
            else:
                for key in chunk:
                    call_errors.pop(key, None)
        pending = retry
    for key in capped:
        reasons.pop(key, None)
        outcome.capped.extend(indexes[key])
    for key, reason in reasons.items():
        for i in indexes[key]:
            outcome.failed[i] = reason
    outcome.call_error = next(iter(call_errors.values()), None)
    return outcome


def _complete(
    task: TaskSpec, backend: AIBackend, budget: CallBudget, payload: str, outcome: BatchOutcome
) -> ResultBatch:
    """Send one call, and again after a passing problem. Each try counts against the budget."""
    for wait in TRANSIENT_WAITS:
        try:
            return backend.complete(task.system, payload, task.schema)
        except AITransientError as err:
            if not budget.take():
                raise
            outcome.calls += 1
            (budget.pause or time.sleep)(max(wait, min(err.retry_after or 0, MAX_WAIT_SECONDS)))
    return backend.complete(task.system, payload, task.schema)


def _call(
    task: TaskSpec,
    backend: AIBackend,
    cache: AICache,
    budget: CallBudget,
    chunk: list[str],
    item_for: dict[str, JSON],
    outcome: BatchOutcome,
    indexes: dict[str, list[int]],
    reasons: dict[str, str],
) -> list[str]:
    """Make one call for `chunk`; store valid results. Returns the keys with no valid result."""
    by_id = {str(n): key for n, key in enumerate(chunk, start=1)}
    payload = build_payload([item_for[k] for k in chunk])
    response = _complete(task, backend, budget, payload, outcome)
    raw: dict[str, JSON] = {}
    for result in response.model_dump().get("results", []):
        rid = str(result.pop("id", ""))
        if rid in by_id and rid not in raw:
            raw[rid] = result
    failed: list[str] = []
    for rid, key in by_id.items():
        if rid not in raw:
            reasons[key] = "missing from the reply"
            failed.append(key)
            continue
        checked = task.validate(item_for[key], raw[rid])
        if isinstance(checked, str):
            reasons[key] = checked
            failed.append(key)
            continue
        reasons.pop(key, None)
        cache.put(key, task.name, backend.model, checked)
        for i in indexes[key]:
            outcome.results[i] = checked
    return failed
