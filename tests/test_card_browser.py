"""The play buttons of a real deck's cards, clicked in Chromium (D42, D43).

Playwright is an optional test dependency, so this is skipped without it, except in CI (D43):

    uv run --group integration playwright install --only-shell chromium
    uv run --group integration pytest tests/test_card_browser.py
"""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fake_ai import FakeBackend, Item, echo_lemma
from fake_tts import FakeTTS

from anki_flashcard_maker.cli import main
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB

pytest.importorskip("playwright", reason="run with: uv run --group integration pytest")

from playwright.sync_api import Error, Page, sync_playwright

# Every clip on the page: its file, whether it is sounding now, and whether it ever has.
STATE = """() => [...document.querySelectorAll("audio")].map(a => ({
  file: a.getAttribute("src"),
  playing: !a.paused && !a.ended && a.currentTime > 0,
  played: a.played.length > 0,
}))"""
ONLY_PLAYING = (
    f"n => {{ const s = ({STATE})(); return s.every((a, i) => a.playing === (i === n)) }}"
)


@dataclass
class Card:
    front: Path
    back: Path
    clips: list[str]  # the files in the order their buttons should appear
    says: dict[str, str]  # each file → the word or sentence it says, as shown on the card


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with sync_playwright() as p:
        try:
            # Playing without a click is allowed here, so a card that tries to is caught.
            chromium = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        except Error as err:
            if "Executable doesn't exist" not in str(err):
                raise
            pytest.skip("no Chromium: uv run playwright install --only-shell chromium")
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser: Any) -> Iterator[Page]:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    yield page
    page.close()
    assert errors == []


def _first_reading(system: str, items: list[Item]) -> list[Item]:
    if items and "options" in items[0]:
        return [{"id": i["id"], "lemma": i["options"][0]["lemma"]} for i in items]
    return echo_lemma(system, items)


def _render(template: str, fields: dict[str, str]) -> str:
    """Fill in an Anki template: {{#Field}}…{{/Field}} and {{Field}}."""
    section = re.compile(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}", re.DOTALL)
    while section.search(template):
        template = section.sub(lambda m: m[2] if fields[m[1]] else "", template)
    return re.sub(r"\{\{(\w+)\}\}", lambda m: fields[m[1]], template)


@pytest.fixture
def card(tmp_path: Path, db_path: Path) -> Card:
    """A verb's card from a deck the command wrote: two word clips and a sentence clip."""
    return _card(tmp_path, db_path, "Он находит.", ["находи́ть", "найти́"])


def _card(tmp_path: Path, db_path: Path, sentence: str, words: list[str]) -> Card:
    """The one card made from `sentence`, which should have buttons for `words`, in this order."""
    text, apkg, out = tmp_path / "t.txt", tmp_path / "out.apkg", tmp_path / "card"
    text.write_text(sentence, encoding="utf-8")
    args = ["deck", str(text), "-o", str(apkg), "--db", str(db_path)]
    args += ["--ai-cache", str(tmp_path / "ai.sqlite"), "--audio-cache", str(tmp_path / "audio")]
    tts = FakeTTS(seconds=20)  # long enough to be still playing when the next one is clicked
    assert main(args, ai_backend=FakeBackend(_first_reading), tts_backend=tts) == 0

    out.mkdir()
    with zipfile.ZipFile(apkg) as z:
        z.extract("collection.anki2", tmp_path)
        media = {name: z.read(index) for index, name in json.loads(z.read("media")).items()}
    for name, data in media.items():
        (out / name).write_bytes(data)
    con = sqlite3.connect(tmp_path / "collection.anki2")
    try:
        (models,) = con.execute("SELECT models FROM col").fetchone()
        ((mid, flds),) = con.execute("SELECT mid, flds FROM notes").fetchall()
    finally:
        con.close()
    model = json.loads(models)[str(mid)]
    names = [f["name"] for f in model["flds"]]
    fields = dict(zip(names, flds.split("\x1f"), strict=True))
    for side in ("qfmt", "afmt"):
        body = _render(model["tmpls"][0][side], fields)
        (out / f"{side}.html").write_text(
            f'<!DOCTYPE html><meta charset="utf-8"><style>{model["css"]}</style>'
            f'<body class="card">{body}</body>',
            encoding="utf-8",
        )

    def clip(spoken: str) -> str:
        (name,) = [n for n, data in media.items() if spoken in data.decode(errors="ignore")]
        return name

    says = {clip(f">{fields['Example']}<"): fields["Example"]}
    with WiktionaryDB(db_path) as db:
        for word in words:
            ipa = [i for e in db.lookup(word) if e.stressed == word for i in e.ipa]
            says[clip(tts.word("x", word, ipa)[0].body)] = word
    order = [*words, fields["Example"]]
    clips = sorted(says, key=lambda name: order.index(says[name]))
    return Card(out / "qfmt.html", out / "afmt.html", clips, says)


# The text just before each button, and how far the button is from the end of it.
BESIDE = """() => [...document.querySelectorAll("button.play")].map(button => {
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let last = null;
  for (let t; (t = texts.nextNode()); ) {
    const before = t.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING;
    if (before && t.data.trim() && t.parentElement.checkVisibility()) last = t;
  }
  const range = document.createRange();
  range.selectNodeContents(last);
  const text = [...range.getClientRects()].pop(), box = button.getBoundingClientRect();
  const middle = (box.top + box.bottom) / 2;
  return {
    text: last.data.trim(),
    gap: box.left - text.right,
    sameLine: text.top <= middle && middle <= text.bottom,
  };
})"""


@pytest.mark.parametrize("width", [360, 1000])
@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize(
    ("sentence", "headwords", "below"),
    [
        ("Он находит.", ["находи́ть"], ["найти́"]),
        ("Он найдёт.", ["найти́"], ["находи́ть"]),  # the other form comes first on the line below
        ("Он использует.", ["испо́льзовать"], []),
        ("Сталь.", ["сталь"], []),
        ("Он делает.", ["де́лать"], ["сде́лать"]),
        ("Большой замок.", ["за́мок", "замо́к"], []),
    ],
)
def test_each_button_plays_the_word_beside_it(
    page: Page,
    tmp_path: Path,
    db_path: Path,
    sentence: str,
    headwords: list[str],
    below: list[str],
    side: str,
    width: int,
) -> None:
    card = _card(tmp_path, db_path, sentence, [*headwords, *below])
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(getattr(card, side).as_uri())
    beside = page.evaluate(BESIDE)
    # The sentence is as long as it is; the words are exactly these.
    assert [b["text"].strip("/ ") for b in beside[:-1]] == [*headwords, *below]
    if len(beside) > 2:  # a long word alone may fill the line, with its button under it
        assert all(b["sameLine"] and 0 <= b["gap"] < 24 for b in beside), beside
    assert page.locator(".lemma button.play").count() == len(headwords)
    assert page.locator(".aspects button.play").count() == len(below)
    assert page.locator(".lemma").inner_text().split() == " / ".join(headwords).split()

    buttons = page.get_by_role("button", name="Play audio")
    for n, spot in enumerate(beside):
        buttons.nth(n).click()
        page.wait_for_function(ONLY_PLAYING, arg=n, timeout=5000)
        (playing,) = [a["file"] for a in page.evaluate(STATE) if a["playing"]]
        assert card.says[playing] == spot["text"].strip("/ ")


@pytest.mark.parametrize("side", ["front", "back"])
def test_silent_until_clicked_then_one_clip_at_a_time(page: Page, card: Card, side: str) -> None:
    page.goto(getattr(card, side).as_uri())
    page.wait_for_timeout(500)
    state = page.evaluate(STATE)
    assert [a["file"] for a in state] == card.clips
    assert not any(a["played"] for a in state)

    buttons = page.get_by_role("button", name="Play audio")
    assert buttons.count() == len(card.clips)
    for n in (0, 1, 2, 0):  # back to the first: a clip can be played again
        buttons.nth(n).click()
        page.wait_for_function(ONLY_PLAYING, arg=n, timeout=5000)
