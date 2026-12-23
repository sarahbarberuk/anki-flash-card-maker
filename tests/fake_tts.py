"""A stand-in for Azure Speech. Tests never call the real service."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FakeTTS:
    """Returns bytes that depend on the SSML. `errors` are raised first, in order."""

    errors: list[Exception] = field(default_factory=list)
    requests_per_minute: int | None = None
    calls: list[str] = field(default_factory=list)

    def synthesize(self, ssml: str) -> bytes:
        self.calls.append(ssml)
        if self.errors:
            raise self.errors.pop(0)
        return b"ID3" + ssml.encode()
