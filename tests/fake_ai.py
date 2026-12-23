"""A scripted stand-in for the Anthropic API. Tests never call the real API."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

Item = dict[str, Any]
# Given the system prompt and the numbered items of one call, return the result dicts
# (each with its "id"), or raise AIBatchFailed.
Responder = Callable[[str, list[Item]], list[Item]]


@dataclass
class FakeBackend:
    respond: Responder
    model: str = "fake-model"
    calls: list[tuple[str, list[Item]]] = field(default_factory=list)

    def complete(self, system: str, payload: str, schema: type[T]) -> T:
        items: list[Item] = json.loads(payload)
        self.calls.append((system, items))
        return schema.model_validate({"results": self.respond(system, items)})


def echo_lemma(system: str, items: list[Item]) -> list[Item]:
    """Resolution: pick the last option. Examples: a valid sentence using the lemma."""
    out: list[Item] = []
    for it in items:
        if "options" in it:
            out.append({"id": it["id"], "lemma": it["options"][-1]["lemma"]})
        else:
            ru = f"Я хочу {it['lemma']} это сегодня утром."
            out.append({"id": it["id"], "ru": ru, "en": "x"})
    return out
