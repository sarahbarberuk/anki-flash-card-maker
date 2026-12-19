"""Write notes to an Anki .apkg with genanki (docs/decisions.md D25).

This is the only module that touches genanki, which has no type hints.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

import genanki

from anki_flashcard_maker.notes import FIELDS, NoteData, render_fields

# Fixed so that re-importing a deck updates its cards instead of adding a second note type.
MODEL_ID = 1_734_598_201
MODEL_NAME = "ankimaker Russian"
AMBIGUOUS_TAG = "ambiguous"

_LABELS = {
    "Glosses": "Meaning",
    "PartOfSpeech": "Part of speech",
    "AspectPartners": "Aspect partners",
    "FormsSeen": "Seen as",
    "Sentence": "Sentence",
    "Etymology": "Etymology",
    "Ancestor": "Oldest ancestor",
    "PIE": "Proto-Indo-European",
    "Cognates": "Cognates",
}

FRONT = '<div class="lemma">{{Lemma}}</div>'

BACK = (
    "{{FrontSide}}\n<hr id=answer>\n"
    + "\n".join(
        f'{{{{#{name}}}}}<section class="{name.lower()}"><h4>{label}</h4>'
        f"<div>{{{{{name}}}}}</div></section>{{{{/{name}}}}}"
        for name, label in _LABELS.items()
    )
    + "\n<footer>Wiktionary, CC BY-SA 4.0</footer>"
)

CSS = """\
.card {
  font-family: "Noto Sans", "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  font-size: 18px;
  line-height: 1.45;
  color: #222;
  background: #fdfdfb;
  max-width: 34em;
  margin: 0 auto;
  padding: 1em;
  text-align: left;
}
.lemma { font-size: 2.4em; text-align: center; margin: 0.4em 0; }
hr#answer { border: none; border-top: 1px solid #ddd; margin: 1em 0; }
section { margin: 0 0 0.9em; }
h4 {
  margin: 0 0 0.15em;
  font-size: 0.7em;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: #888;
}
ol { margin: 0; padding-left: 1.3em; }
.sub { font-weight: 600; margin-top: 0.3em; }
.etymology, .ancestor, .pie, .cognates { font-size: 0.85em; }
.sentence b { color: #1a5fb4; }
footer { margin-top: 1.5em; font-size: 0.65em; color: #aaa; text-align: center; }
.nightMode .card, .card.nightMode { color: #e6e6e6; background: #1e1e1e; }
.nightMode hr#answer { border-top-color: #444; }
.nightMode .sentence b { color: #8ab4f8; }
"""

MODEL = genanki.Model(
    MODEL_ID,
    MODEL_NAME,
    fields=[{"name": name} for name in FIELDS],
    templates=[{"name": "Russian → English", "qfmt": FRONT, "afmt": BACK}],
    css=CSS,
)


def deck_id(deck_name: str) -> int:
    """A stable deck ID derived from the deck's name."""
    return int.from_bytes(hashlib.sha256(deck_name.encode()).digest()[:4]) | (1 << 31)


def note_guid(lemma: str) -> str:
    return str(genanki.guid_for("ankimaker", lemma))


def write_apkg(notes: Iterable[NoteData], path: Path, deck_name: str) -> int:
    """Write the notes to `path` as one deck. Returns the number of notes written."""
    deck = genanki.Deck(deck_id(deck_name), deck_name)
    for note in notes:
        fields = render_fields(note)
        deck.add_note(
            genanki.Note(
                model=MODEL,
                fields=[fields[name] for name in FIELDS],
                tags=[AMBIGUOUS_TAG] if note.ambiguous else [],
                guid=note_guid(note.lemma),
            )
        )
    genanki.Package(deck).write_to_file(str(path))
    return len(deck.notes)
