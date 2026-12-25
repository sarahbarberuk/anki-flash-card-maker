"""The page itself, used in Chromium as a person would, on a phone and on a desktop (D54, D59).

uv run --group integration playwright install --only-shell chromium
uv run --group integration pytest tests/test_web_browser.py
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fake_ai import Item, echo_lemma
from web_world import TEXT, WebWorld, http_error, set_limits, wait_for, web_world

pytest.importorskip("playwright", reason="run with: uv run --group integration pytest")

from playwright.sync_api import Browser, Error, Page, expect, sync_playwright

PHONE: dict[str, Any] = {
    "viewport": {"width": 390, "height": 844},
    "is_mobile": True,
    "has_touch": True,
    "device_scale_factor": 2,
}
DESKTOP: dict[str, Any] = {"viewport": {"width": 1280, "height": 900}}
SMALLEST = PHONE | {"viewport": {"width": 320, "height": 568}}


@pytest.fixture(scope="module")
def chromium() -> Iterator[Browser]:
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Error as err:
            if "Executable doesn't exist" not in str(err):
                raise
            pytest.skip("no Chromium: uv run playwright install --only-shell chromium")
        yield browser
        browser.close()


@pytest.fixture
def web(tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[WebWorld]:
    with web_world(tmp_path, db_path, monkeypatch) as world:
        yield world


@pytest.fixture
def open_page(chromium: Browser) -> Iterator[Callable[..., Page]]:
    """Opens the page as a new visitor would. Any script error fails the test."""
    contexts, errors = [], []

    def open_page(url: str, device: dict[str, Any] = PHONE) -> Page:
        context = chromium.new_context(accept_downloads=True, **device)
        context.set_default_timeout(10_000)
        contexts.append(context)
        page = context.new_page()
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(url)
        return page

    yield open_page
    for context in contexts:
        context.close()
    assert errors == []


def press(page: Page, name: str) -> None:
    button = page.get_by_role("button", name=name, exact=True)
    if page.evaluate("navigator.maxTouchPoints"):
        button.tap()
    else:
        button.click()


def title(page: Page, words: str) -> None:
    expect(page.get_by_role("heading", level=1)).to_have_text(re.compile(words))


def paste(page: Page, text: str = TEXT) -> None:
    page.get_by_label("Your Russian text").fill(text)
    press(page, "Check the text")


def fits(page: Page) -> None:
    """Nothing is cut off sideways, and everything to press is big enough for a thumb."""
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    small = page.evaluate(
        """() => [...document.querySelectorAll("button, a, input, textarea, .tick")]
          .filter(e => e.offsetParent && e.type !== "checkbox")
          .filter(e => e.getBoundingClientRect().height < 44)
          .map(e => e.outerHTML)"""
    )
    assert small == []
    main = page.locator("main .main:visible")
    assert main.count() <= 1  # one obvious thing to do


# The whole journey


@pytest.mark.parametrize("device", [PHONE, DESKTOP], ids=["phone", "desktop"])
def test_paste_check_make_download_and_import_keeping_progress(
    web: WebWorld,
    open_page: Callable[..., Page],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    device: dict[str, Any],
) -> None:
    pytest.importorskip("anki")
    from anki.collection import Collection
    from test_reimport import START, _fields, _import, _progress, _study

    monkeypatch.setattr("genanki.package.time", SimpleNamespace(time=lambda: START))
    col = Collection(str(tmp_path / "collection.anki2"))

    def journey(text: str, cards: int) -> Path:
        page = open_page(web.url, device)
        title(page, "Paste some Russian")
        expect(page.locator("#today")).to_contain_text("Sound is working")
        fits(page)
        web.log.clear()
        paste(page, text)
        title(page, f"^{cards} cards to make$")
        expect(page.locator("#fact-time")).to_have_text(re.compile(r"^About \d+ minutes?$"))
        expect(page.locator("#fact-left")).to_have_text(re.compile(r"^\d+% left$"))
        expect(page.locator("#words li").first).to_contain_text("находи́ть")
        fits(page)
        assert web.log == []  # Check sent nothing
        press(page, "Make the deck")
        title(page, "Your deck is ready")
        expect(page.locator("#done-lead")).to_have_text(f"{cards} cards in “Russian”.")
        fits(page)
        with page.expect_download() as download:
            page.get_by_role("link", name="Download the deck").click()
        assert download.value.suggested_filename == "Russian.apkg"
        path = tmp_path / f"downloaded-{cards}.apkg"
        download.value.save_as(path)
        press(page, "Make another deck")
        title(page, "Paste some Russian")
        assert page.get_by_label("Your Russian text").input_value() == ""
        return path

    try:
        _import(col, journey(TEXT, 3))
        fields = ("Example", "WordAudio", "SentenceAudio")
        assert all(n[name] for n in _fields(col).values() for name in fields)
        _study(col)
        progress = _progress(col)
        # Another text later, with the same words and a new one.
        monkeypatch.setattr("genanki.package.time", SimpleNamespace(time=lambda: START + 600))
        log = _import(col, journey(TEXT + " Он знает.", 4))
        assert len(log.new) == 1 and len(log.updated) == 3
        cards, reviews = _progress(col)
        assert [c for c in cards if c in progress[0]] == progress[0]
        assert reviews == progress[1]
        assert all(n["Example"] and n["SentenceAudio"] for n in _fields(col).values())
        assert list(col.media.check().missing) == []
    finally:
        col.close()


# Closing, coming back and cancelling


def _start(web: WebWorld, page: Page, clips: int = 3) -> None:
    web.clips_before_gate = clips
    web.clip_gate.clear()
    paste(page)
    press(page, "Make the deck")
    title(page, "Making your deck")
    expect(page.locator("#stage")).to_have_text(f"Recording the sound: {clips} of 8")


def test_closing_the_page_does_not_stop_the_deck(
    web: WebWorld, open_page: Callable[..., Page]
) -> None:
    page = open_page(web.url)
    _start(web, page)
    fits(page)
    page.close()
    web.clips_before_gate = 6  # it goes on by itself
    web.clip_gate.set()
    web.clip_gate.clear()
    wait_for(lambda: web.job()["done"] >= 4)
    again = open_page(web.url, DESKTOP)  # another device, even
    title(again, "Making your deck")
    expect(again.locator("#stage")).to_have_text(re.compile(r"Recording the sound: [4-7] of 8"))
    web.clip_gate.set()
    title(again, "Your deck is ready")
    third = open_page(web.url)
    title(third, "Your deck is ready")


def test_cancel_and_carry_on(web: WebWorld, open_page: Callable[..., Page]) -> None:
    page = open_page(web.url)
    _start(web, page)
    press(page, "Cancel")
    expect(page.locator("#stage")).to_have_text("Stopping…")
    web.clip_gate.set()
    title(page, "Stopped")
    expect(page.locator("#problem-text")).to_contain_text("Everything finished so far is kept")
    fits(page)
    web.log.clear()
    press(page, "Carry on")
    title(page, "3 cards to make")
    press(page, "Make the deck")
    title(page, "Your deck is ready")
    assert web.log.count("clip") == 4 and "ai" not in web.log


def test_the_app_closing_and_starting_again(web: WebWorld, open_page: Callable[..., Page]) -> None:
    page = open_page(web.url)
    _start(web, page)
    port, listen_again = web.port, web.start
    assert web.server is not None and web.workshop is not None
    web.server.should_exit = True
    wait_for(lambda: web.workshop._watcher.stop.is_set())  # type: ignore[union-attr]
    web.clip_gate.set()
    web.stop()
    expect(page.get_by_text("The app isn't answering.")).to_be_visible()
    assert page.locator("#offline").is_visible()
    web.wanted_port = port
    listen_again()
    title(page, "Your last deck wasn't finished")
    expect(page.locator("#offline")).to_be_hidden()
    press(page, "Try again")
    press(page, "Make the deck")
    title(page, "Your deck is ready")


def test_a_double_tap_makes_one_deck(web: WebWorld, open_page: Callable[..., Page]) -> None:
    web.ai_gate.clear()
    page = open_page(web.url)
    paste(page)
    title(page, "3 cards to make")
    page.evaluate("() => { const b = document.getElementById('make'); b.click(); b.click(); }")
    title(page, "Making your deck")
    web.ai_gate.set()
    title(page, "Your deck is ready")
    assert web.log.count("ai") == 1


def test_a_second_tab_sees_the_deck_being_made(
    web: WebWorld, open_page: Callable[..., Page]
) -> None:
    other = open_page(web.url, DESKTOP)
    paste(other, "Он находит.")
    title(other, "1 card to make")
    page = open_page(web.url)
    _start(web, page)
    press(other, "Make the deck")
    title(other, "Making your deck")
    web.clip_gate.set()
    title(other, "Your deck is ready")
    expect(other.locator("#done-lead")).to_contain_text("3 cards")


# When something goes wrong


def test_sound_that_stops_after_the_page_opened(
    web: WebWorld, open_page: Callable[..., Page]
) -> None:
    page = open_page(web.url)
    expect(page.locator("#today")).to_contain_text("Sound is working")
    web.check_error = http_error(403)
    paste(page)
    press(page, "Make the deck")
    title(page, "Sound isn't working right now")
    expect(page.locator("#today")).to_contain_text("Sound isn't working right now")
    expect(page.locator("#today")).not_to_contain_text("Sound is working")


def test_the_limit_reached_while_making_offers_no_pointless_try(
    web: WebWorld, open_page: Callable[..., Page]
) -> None:
    page = open_page(web.url)
    paste(page)
    title(page, "3 cards to make")
    set_limits(anthropic_usd=0)
    press(page, "Make the deck")
    title(page, "This month's limit has been reached")
    expect(page.get_by_role("button", name="Try again")).to_be_hidden()
    expect(page.get_by_role("button", name="Change the text")).to_be_visible()


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Hello, how are you?", "I couldn't find any Russian words"),
        ("Он находит. " * 300, "That text is too long"),
        ("", "There's nothing to check yet"),
    ],
)
def test_a_text_it_cannot_use(
    web: WebWorld, open_page: Callable[..., Page], text: str, words: str
) -> None:
    page = open_page(web.url, SMALLEST)
    paste(page, text)
    expect(page.get_by_role("alert").filter(has_text=words)).to_be_visible()
    assert page.get_by_label("Your Russian text").input_value() == text  # nothing is lost
    fits(page)
    paste(page)
    title(page, "3 cards to make")
    expect(page.locator("#text-problem")).to_be_hidden()


def test_the_month_is_used_up_before_starting(
    web: WebWorld, open_page: Callable[..., Page]
) -> None:
    set_limits(anthropic_usd=0)
    page = open_page(web.url)
    paste(page)
    alert = page.get_by_role("alert").filter(has_text="This month's limit has been reached")
    expect(alert).to_contain_text(re.compile(r"You can make more decks from 1 \w+\."))
    assert web.log.count("ai") == web.log.count("clip") == 0


def test_the_ai_is_down(web: WebWorld, open_page: Callable[..., Page]) -> None:
    web.ai_status = 529
    page = open_page(web.url)
    paste(page)
    press(page, "Make the deck")
    title(page, "Sentences can't be written right now")
    expect(page.locator("#problem-text")).to_contain_text("Wait a few minutes, then try again")
    expect(page.locator(".choice")).to_have_count(0)  # going without sound wouldn't help
    fits(page)
    web.ai_status = 200
    press(page, "Try again")
    press(page, "Make the deck")
    title(page, "Your deck is ready")


def test_azure_is_switched_off_and_going_without_needs_a_tick(
    web: WebWorld, open_page: Callable[..., Page]
) -> None:
    web.check_error = http_error(403)
    page = open_page(web.url)
    expect(page.locator("#today")).to_contain_text("Sound isn't working right now")
    paste(page)
    press(page, "Make the deck")
    title(page, "Sound isn't working right now")
    assert "ai" not in web.log
    expect(page.locator("#today")).to_contain_text("Sound isn't working right now")
    fits(page)
    choice = page.locator(".choice")
    expect(choice).to_contain_text("This can remove sound you already have.")
    button = choice.get_by_role("button")
    expect(button).to_be_disabled()
    page.evaluate("() => document.querySelector('.choice button').click()")
    assert web.job()["state"] == "failed"
    choice.get_by_role("checkbox").tap()
    expect(button).to_be_enabled()
    choice.get_by_role("checkbox").tap()
    expect(button).to_be_disabled()
    choice.get_by_role("checkbox").tap()
    button.tap()
    title(page, "Your deck is ready")
    summary = page.locator("#summary")
    expect(summary).to_contain_text("Some sound is missing")
    expect(summary).to_contain_text("removes the sound they have now")
    expect(summary).to_contain_text("находи́ть")
    fits(page)


def test_too_little_left_for_the_sound(web: WebWorld, open_page: Callable[..., Page]) -> None:
    set_limits(azure_characters=20)
    page = open_page(web.url)
    paste(page)
    title(page, "3 cards to make")
    expect(page.get_by_role("button", name="Make the deck")).to_be_hidden()
    expect(page.locator(".choice").get_by_role("button")).to_be_disabled()
    fits(page)
    page.locator(".choice").get_by_role("checkbox").tap()
    page.locator(".choice").get_by_role("button").tap()
    title(page, "Your deck is ready")


def test_what_was_left_out_is_shown(web: WebWorld, open_page: Callable[..., Page]) -> None:
    def bad_for_one(system: str, items: list[Item]) -> list[Item]:
        out = echo_lemma(system, items)
        for item, answer in zip(items, out, strict=True):
            if item["lemma"] == "делать":
                answer["ru"] = "Да."
        return out

    web.respond = bad_for_one
    page = open_page(web.url)
    paste(page, TEXT + " Абырвалгус.")
    expect(page.locator("#not-found")).to_contain_text("абырвалгус")
    press(page, "Make the deck")
    title(page, "Your deck is ready")
    expect(page.locator("#summary")).to_contain_text("Left out this time")
    expect(page.locator("#summary")).to_contain_text("делать")


def test_text_is_never_run_as_code(web: WebWorld, open_page: Callable[..., Page]) -> None:
    page = open_page(web.url)
    page.get_by_label("Name for the deck").fill("<img src=x onerror=alert(1)>")
    paste(page, TEXT + " <img src=x onerror=alert(1)>")
    expect(page.locator("#checked-lead")).to_contain_text("<img src=x")
    press(page, "Make the deck")
    title(page, "Your deck is ready")
    expect(page.locator("#done-lead")).to_contain_text("<img src=x")
    assert page.locator("main img").count() == 0


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_words_can_be_read(web: WebWorld, open_page: Callable[..., Page], scheme: str) -> None:
    """Contrast of at least 4.5 for all the text on each step (WCAG AA)."""
    page = open_page(web.url, PHONE | {"color_scheme": scheme})
    contrast = """() => {
      const rgb = c => c.match(/[\\d.]+/g).map(Number);
      const light = c => { const [r, g, b] = rgb(c).map(v => { v /= 255;
        return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
      const behind = e => { for (; e; e = e.parentElement) {
        const c = getComputedStyle(e).backgroundColor;
        if (rgb(c).length < 4 || rgb(c)[3] === 1) return c; } return "rgb(255, 255, 255)"; };
      return [...document.querySelectorAll("body *")].filter(e => e.offsetParent &&
          !e.disabled && [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()))
        .map(e => { const [a, b] = [light(getComputedStyle(e).color), light(behind(e))];
          return [(Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), e.textContent.slice(0, 40)]; })
        .filter(([ratio]) => ratio < 4.5); }"""
    assert page.evaluate(contrast) == []
    paste(page, "Hello")
    expect(page.get_by_role("alert").first).to_be_visible()
    assert page.evaluate(contrast) == []
    web.check_error = http_error(403)
    paste(page)
    title(page, "to make")
    assert page.evaluate(contrast) == []
    press(page, "Make the deck")
    title(page, "Sound isn't working")
    assert page.evaluate(contrast) == []


def test_every_step_fits_the_smallest_phone(web: WebWorld, open_page: Callable[..., Page]) -> None:
    page = open_page(web.url, SMALLEST)
    page.get_by_label("Name for the deck").fill("Оченьдлинноеимяколоды" * 4)
    _start(web, page)
    fits(page)
    web.clip_gate.set()
    title(page, "Your deck is ready")
    fits(page)


# Another website, open in the same browser


def test_another_website_can_do_nothing(web: WebWorld, open_page: Callable[..., Page]) -> None:
    _start(web, open_page(web.url))  # a deck is being made, which it could try to stop
    before = list(web.log)

    class Evil(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<iframe id=f></iframe><form id=go method=post></form>")

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Evil)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for host in ("localhost", "127.0.0.1"):  # the same site as ours, and another one
            page = open_page(f"http://{host}:{server.server_port}/")
            read = page.evaluate(
                """async (url) => {
                  const got = [];
                  const body = JSON.stringify({text: "Он находит.", name: "x"});
                  const headers = {"Content-Type": "application/json"};
                  const tries = [
                    ["/api/state", {}], ["/api/sound", {}], ["/api/deck/x", {}],
                    ["/api/check", {method: "POST", body}],
                    ["/api/check", {method: "POST", body, headers}],
                    ["/api/cancel", {method: "POST"}], ["/api/clear", {method: "POST"}],
                  ];
                  for (const [path, options] of tries) {
                    for (const mode of ["cors", "no-cors"]) {
                      try {
                        const reply = await fetch(url + path, {...options, mode});
                        const words = await reply.text();
                        if (words) got.push(path + ": " + words);
                      } catch {}
                    }
                  }
                  return got;
                }""",
                web.url,
            )
            assert read == []
            # In a frame, to trick someone into pressing its buttons.
            page.evaluate("url => { document.getElementById('f').src = url }", web.url)
            page.wait_for_timeout(300)
            assert not any(f.locator("#paste").count() for f in page.frames if f != page.main_frame)
            # A form that sends itself.
            page.evaluate(
                "url => { const f = document.getElementById('go'); f.action = url; f.submit(); }",
                web.url + "/api/make",
            )
            page.wait_for_load_state()
    finally:
        server.shutdown()
        server.server_close()
    job = web.job()
    assert job["state"] == "running" and not job["stopping"] and web.log == before
    web.clip_gate.set()
    assert web.finished()["state"] == "done"
