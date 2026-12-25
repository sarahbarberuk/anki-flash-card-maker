"""Everything the page says when something goes wrong: what happened, whether anything is lost, and
what to do next, for someone who isn't technical (D54). The technical reason is printed in the
terminal instead, and never reaches the page."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from anki_flashcard_maker.planning import MAX_TEXT_CHARS

# The page's main button after a problem: check the same text again, change it, or neither.
Action = Literal["again", "text", "none"]


@dataclass(frozen=True, slots=True)
class Message:
    title: str
    text: str
    action: Action = "again"
    # Whether making the deck without the missing sound would help, so it can be offered.
    without_sound: bool = False

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


_KEPT = "The deck hasn't been made, but your text is still here and everything finished is kept."
_OWNER = "Ask whoever set it up to look at the window it was started from."

EMPTY = Message("There's nothing to check yet", "Paste some Russian text into the box.", "text")
NO_RUSSIAN = Message(
    "I couldn't find any Russian words in that text",
    "Paste text written in Russian letters, like «Привет, как дела?»",
    "text",
)
ONLY_COMMON = Message(
    "That text only has very common words",
    "Words like «и», «я» and «в» don't get cards. Paste a longer text.",
    "text",
)
NOT_IN_DICTIONARY = Message(
    "None of those words are in the dictionary",
    "Try another text, or look for spelling mistakes in this one.",
    "text",
)
CHECK_AGAIN = Message(
    "This text needs checking again",
    "That's because the page was open for a while. Nothing is lost. Press Try again to check it.",
)
BUSY = Message(
    "A deck is already being made",
    "Only one can be made at a time. Wait for it to finish, then make yours.",
    "none",
)
SENTENCES_OFF = Message(
    "Sentences can't be written right now",
    f"{_KEPT} Wait a few minutes, then try again. If it keeps happening, ask whoever set it up.",
)
TOO_MANY_TRIES = Message(
    "This deck is taking more tries than usual",
    f"{_KEPT} Try again to carry on from there.",
)
NO_SENTENCES = Message(
    "None of the sentences came out right",
    "The deck hasn't been made. Your text is still here. Try again, or paste a different text.",
)
SOUND_OFF = Message(
    "Sound isn't working right now",
    f"{_KEPT} Try again later, or make the deck without the missing sound.",
    without_sound=True,
)
SOME_SOUND_MISSING = Message(
    "Some of the sound couldn't be made",
    f"{_KEPT} Try again, or make the deck without the missing sound.",
    without_sound=True,
)
NEEDS_SETTING_UP = Message(
    "The app needs setting up",
    f"The deck hasn't been made. Your text is still here. {_OWNER}",
)
CANT_SAVE = Message(
    "The deck couldn't be saved",
    f"There may be no space left on the computer. {_KEPT} Make some space, then try again.",
)
USAGE_UNKNOWN = Message(
    "I can't tell how much has been used this month",
    f"To keep the cost down, no deck is made until that is fixed. {_OWNER}",
)
UNFINISHED = Message(
    "Your last deck wasn't finished",
    "The app was closed while it was being made. Everything finished is kept. "
    "Try again to carry on from there.",
)
UNEXPECTED = Message(
    "Something went wrong",
    f"{_KEPT} Try again. If it happens again: {_OWNER[0].lower()}{_OWNER[1:]}",
)
BAD_REQUEST = Message("Something went wrong", "Open the page again, then try again.", "none")


def too_long(length: int | None) -> Message:
    """`length` is None if it was too much even to count."""
    has = "It's far longer than that" if length is None else f"Yours has {length:,}"
    return Message(
        "That text is too long",
        f"The most is {MAX_TEXT_CHARS:,} characters, about two pages. {has}. "
        "Shorten it, or make a deck from one part at a time.",
        "text",
    )


def limit(until: str, *, without_sound: bool = False) -> Message:
    text = (
        f"It's there to keep the cost down. You can make more decks from {until}. "
        "Everything finished is kept."
    )
    if without_sound:
        text += " Or make this one now, without the missing sound."
    return Message("This month's limit has been reached", text, "none", without_sound=without_sound)


def every_message() -> list[Message]:
    fixed = [m for m in globals().values() if isinstance(m, Message)]
    return [
        *fixed,
        too_long(5210),
        too_long(None),
        limit("1 February"),
        limit("1 February", without_sound=True),
    ]
