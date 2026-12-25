"""SSML for one clip. Azure bills every character inside <voice>, markup included."""

from __future__ import annotations

import re
from dataclasses import dataclass
from xml.sax.saxutils import escape, quoteattr

AZURE = "azure"


@dataclass(frozen=True, slots=True)
class Clip:
    """One piece of speech: the voice, what it is given to say, and the service it belongs to. For
    Azure the body is what goes inside <voice>; another service has its own notation."""

    voice: str
    body: str
    service: str = AZURE

    @property
    def chars(self) -> int:
        """Billable characters: every code point of the body (D39)."""
        return len(self.body)

    @property
    def ssml(self) -> str:
        """Azure's request for the clip."""
        return (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="ru-RU">'
            f"<voice name={quoteattr(self.voice)}>{self.body}</voice></speak>"
        )


def billable_chars(ssml: str) -> int:
    """`Clip.chars` for a whole document; all of it if there is no <voice>."""
    body = re.search(r"<voice [^>]*>(.*)</voice>", ssml, re.DOTALL)
    return len(body[1] if body else ssml)


def text_body(text: str) -> str:
    return escape(text)


def phoneme_body(text: str, ipa: str) -> str:
    return f'<phoneme alphabet="ipa" ph={quoteattr(ipa)}>{escape(text)}</phoneme>'
