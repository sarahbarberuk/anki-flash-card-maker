"""Write notes to an Anki .apkg with genanki (docs/decisions.md D25; card design D27, D35, D42).

This is the only module that touches genanki, which has no type hints.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Iterable
from pathlib import Path

import genanki

from anki_flashcard_maker.notes import FIELDS, NoteData, render_fields

# Fixed so that re-importing a deck updates its cards instead of adding a second note type.
# Changed whenever the field list changes, because Anki cannot map old notes onto new fields:
# Template and CSS changes do not need a new ID (D40).
# 1_734_598_201 → …202 (D27) → …203 (D35: ExampleSource, WordAudio, SentenceAudio).
MODEL_ID = 1_734_598_203
MODEL_NAME = "ankimaker Russian (v3)"
AMBIGUOUS_TAG = "ambiguous"
AI_RESOLVED_TAG = "ai-resolved-ambiguity"


# Swaps each <audio> player for a small play button (D42). If scripts do not run, the plain
# player stays. A real <button> with class "tappable" is what the phone apps leave alone when
# deciding whether a tap flips the card. The blur keeps the space bar for "Show answer".
# Must not contain doubled braces: Anki would read them as a field.
# First, headwords that are repeated with a button beside each (D60) lose their plain copy.
AUDIO_SCRIPT = """<script>
document.querySelectorAll(".lemma .each").forEach(function (each) {
  var plain = each.closest(".lemma").querySelector(".plain");
  if (plain) { plain.remove(); }
});
document.querySelectorAll(".audio audio[controls]").forEach(function (player) {
  var button = document.createElement("button");
  button.type = "button";
  button.className = "play tappable";
  button.setAttribute("aria-label", "Play audio");
  button.innerHTML =
    '<svg viewBox="0 0 64 64"><circle cx="32" cy="32" r="29"/>' +
    '<path d="M24 18 L48 32 L24 46 Z"/></svg>';
  button.onclick = function (event) {
    event.stopPropagation();
    button.blur();
    document.querySelectorAll(".audio audio").forEach(function (other) { other.pause(); });
    player.currentTime = 0;
    player.play();
  };
  player.removeAttribute("controls");
  player.after(button);
});
</script>"""


def _face(*, answer: bool) -> str:
    """The card body (D27). The back repeats it with the answer and translation filled in;
    the front keeps an empty answer slot so the layout does not jump."""
    answer_html = '<div class="answer">{{Answer}}</div>' if answer else ""
    translation = (
        '{{#ExampleTranslation}}<div class="translation">{{ExampleTranslation}}</div>'
        "{{/ExampleTranslation}}"
        if answer
        else ""
    )
    return (
        '<div class="panel">\n'
        '{{#PosBadge}}<div class="badges">{{PosBadge}}</div>{{/PosBadge}}\n'
        '<div class="lemma"><span class="plain">{{Lemma}}</span>'
        '{{#WordAudio}}<span class="audio">{{WordAudio}}</span>{{/WordAudio}}</div>\n'
        '{{#AspectPair}}<div class="aspects">{{AspectPair}}</div>{{/AspectPair}}\n'
        '{{#PresentForms}}<div class="present">{{PresentForms}}</div>{{/PresentForms}}\n'
        '<hr class="dash short">\n'
        f'<div class="answer-slot">{answer_html}</div>\n'
        '<hr class="dash">\n'
        '{{#Example}}<div class="example">{{Example}}'
        '{{#SentenceAudio}}<span class="audio">{{SentenceAudio}}</span>{{/SentenceAudio}}'
        "</div>{{/Example}}\n"
        f"{translation}\n"
        "</div>"
    )


FRONT = _face(answer=False) + "\n" + AUDIO_SCRIPT

BACK = (
    '<details class="etymology"><summary>Etymology</summary>'
    '<div class="ety-body">{{Etymology}}</div></details>\n'
    + _face(answer=True)
    + "\n<footer>Wiktionary, CC BY-SA 4.0</footer>\n"
    + AUDIO_SCRIPT
)

CSS = """\
.card {
  font-family: "Noto Sans", "Roboto", "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  font-size: 18px;
  line-height: 1.4;
  color: #222;
  background: #eef0f3;
  margin: 0;
  padding: 0.8em;
  text-align: center;
}
.panel {
  max-width: 30em;
  margin: 0.6em auto;
  padding: 1.4em 1em 1.6em;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.12);
}
.badges { margin-bottom: 0.8em; }
.pos {
  display: inline-block;
  margin: 0 0.15em;
  padding: 0.05em 0.45em;
  border-radius: 4px;
  font-size: 0.8em;
  background: #dde0e5;
  color: #555;
}
.lemma { font-size: 2.3em; line-height: 1.2; margin: 0.15em 0 0.3em; }
.aspects { font-size: 0.95em; color: #444; margin-bottom: 0.5em; }
.asp { font-size: 0.7em; color: #888; letter-spacing: 0.04em; }
.sep { color: #aaa; margin: 0 0.3em; }
.present { display: flex; justify-content: center; flex-wrap: wrap; gap: 0.3em 1.2em; }
.pres { white-space: nowrap; }
.pron { color: #888; }
hr.dash { border: none; border-top: 1px dashed #bbb; margin: 1.1em auto; }
hr.dash.short { width: 50%; }
.answer-slot { min-height: 2.2em; display: flex; align-items: center; justify-content: center; }
.answer { font-size: 1.2em; }
.example { font-size: 1.25em; }
.translation { margin-top: 0.3em; color: #666; }
.audio { margin-left: 0.3em; white-space: nowrap; }
.said { white-space: nowrap; }
.audio .each { white-space: normal; }
.audio audio[controls] { height: 32px; max-width: 45%; vertical-align: middle; }
.play { margin: 0; padding: 0.15em; border: none; background: none; cursor: pointer; }
.replay-button { margin: 0 0.1em; text-decoration: none; }
.play svg, .replay-button svg { width: 26px; height: 26px; vertical-align: middle; }
.play svg circle, .replay-button svg circle { fill: #fff; stroke: #4a6ee0; stroke-width: 3; }
.play svg path, .replay-button svg path { fill: #4a6ee0; stroke: #4a6ee0; }
details.etymology {
  max-width: 30em;
  margin: 0.2em auto;
  border: 2px solid #4a6ee0;
  border-radius: 8px;
  background: #fff;
  text-align: left;
}
details.etymology summary {
  padding: 0.25em;
  text-align: center;
  cursor: pointer;
}
details.etymology[open] summary { background: #4a6ee0; color: #fff; }
.ety-body { padding: 0.4em 1em 0.8em; font-size: 0.95em; }
.ety-entry + .ety-entry { margin-top: 0.8em; }
.ety-head, .part-head { font-weight: 700; }
.ety-pos { font-weight: 400; font-size: 0.75em; color: #888; }
.ety-body ul { margin: 0.1em 0 0.4em; padding-left: 1.4em; list-style: circle; }
.parts { margin-left: 1.6em; }
.part { margin-top: 0.4em; }
.chain, .cognates, .unknown { margin-top: 0.4em; }
.arrow { color: #888; }
.unknown { color: #888; font-style: italic; }
footer { margin-top: 1em; font-size: 0.65em; color: #999; }
.nightMode .card, .card.nightMode { color: #e6e6e6; background: #1e1f22; }
.nightMode .panel, .nightMode details.etymology { background: #2c2f35; box-shadow: none; }
.nightMode .pos { background: #4a4e57; color: #ddd; }
.nightMode .aspects { color: #ccc; }
.nightMode .translation, .nightMode .pron, .nightMode .asp { color: #aaa; }
.nightMode hr.dash { border-top-color: #666; }
.nightMode .play svg circle, .nightMode .replay-button svg circle { fill: #2c2f35; }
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


def _tags(note: NoteData) -> list[str]:
    tags = [AMBIGUOUS_TAG] if note.ambiguous else []
    if note.ai_resolved:
        tags.append(AI_RESOLVED_TAG)
    return tags


def write_apkg(
    notes: Iterable[NoteData],
    path: Path,
    deck_name: str,
    media: Iterable[Path] = (),
    *,
    autoplay: bool = False,
) -> int:
    """Write the notes and their audio files (`media`) to `path` as one deck. Returns the
    number of notes written. If anything fails, a deck already at `path` is unchanged (D58)."""
    deck = genanki.Deck(deck_id(deck_name), deck_name)
    for note in notes:
        fields = render_fields(note, autoplay=autoplay)
        deck.add_note(
            genanki.Note(
                model=MODEL,
                fields=[fields[name] for name in FIELDS],
                tags=_tags(note),
                guid=note_guid(note.lemma),
            )
        )
    target = path.resolve()  # so that a link to a deck stays a link
    # In the same folder: a move from another disk is a copy, which can stop halfway.
    part = target.with_name(f".ankimaker-{uuid.uuid4().hex}.part")
    try:
        genanki.Package(deck, media_files=[str(p) for p in media]).write_to_file(str(part))
        with part.open("rb+") as file:
            os.fsync(file.fileno())
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return len(deck.notes)
