"""What a request to Claude costs, in millionths of a US dollar (D55, D56)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from anki_flashcard_maker.usage import SpendingError


@dataclass(frozen=True, slots=True)
class Price:
    """US dollars per million tokens, which is also millionths of a dollar per token. Prompts
    over `long_prompt` tokens cost `long_factor` times as much, for both input and output."""

    input: float
    output: float
    long_prompt: int
    long_factor: float


# platform.claude.com/docs/en/models/haiku-5-5/overview, checked 2026-12-25.
PRICES = {"claude-haiku-5-5": Price(0.10, 0.50, long_prompt=100_000, long_factor=5)}

# Processing kept in the US costs 1.1 times as much. A workspace can have that as its default,
# which can't be seen before a call, so every call is counted at it (D56).
US_ONLY_FACTOR = 1.1


def cost(model: str, input_tokens: int, output_tokens: int) -> int:
    price = PRICES.get(model)
    if price is None:
        raise SpendingError(
            f"the price of the model {model} isn't known, so nothing was sent. "
            "Add it to ai/pricing.py"
        )
    factor = price.long_factor if input_tokens > price.long_prompt else 1
    amount = (input_tokens * price.input + output_tokens * price.output) * factor
    # Rounded first, or 1210.0000000000002 would become 1211.
    return math.ceil(round(amount * US_ONLY_FACTOR, 6))
