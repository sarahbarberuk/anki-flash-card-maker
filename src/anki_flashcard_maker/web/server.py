"""Serves the page and answers it, on this computer only (D48, D49, D59).

A browser will send a request here for any website that asks it to. So every request is refused
unless it is for this address and comes from this page: see `OnlyThisPage`."""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import traceback
import webbrowser
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, ValidationError
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from anki_flashcard_maker.web import messages
from anki_flashcard_maker.web.jobs import Refused, Workshop

ADDRESS = "127.0.0.1"  # never a setting: anything else lets other computers in (D48)
DEFAULT_PORT = 8765
STATIC = Path(__file__).parent / "static"
MAX_BODY_BYTES = 200_000  # far more than the longest text
_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_HEADERS = {
    "Content-Security-Policy": _POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class _Asked(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CheckAsked(_Asked):
    text: StrictStr
    name: StrictStr = ""


class MakeAsked(_Asked):
    check: StrictStr
    without_missing_sound: StrictBool


class OnlyThisPage:
    """Refuses anything another website could make a browser send. Nothing it didn't expect is
    passed on either: the web server would print it as it stands, with any key in it."""

    def __init__(self, app: ASGIApp, port: int, tell: Callable[[str], None]) -> None:
        self._app = app
        self._tell = tell
        self._hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}

    def _allowed(self, scope: Scope) -> bool:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        # A website can point its own name at this computer, but the browser still says the name.
        if host not in self._hosts:
            return False
        if not scope["path"].startswith("/api/"):
            return True
        if headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            return False
        origin = headers.get("origin")
        if scope["method"] in ("GET", "HEAD"):
            return origin in (None, f"http://{host}")
        # A form can't send this type, and a script on another site would have to ask first.
        kind = headers.get("content-type", "").split(";")[0].strip()
        return origin == f"http://{host}" and kind == "application/json"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":
            return

        started = False

        async def with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message).update(_HEADERS)
            await send(message)

        if not self._allowed(scope):
            refused = JSONResponse({"problem": messages.BAD_REQUEST.as_json()}, 403)
            await refused(scope, receive, with_headers)
            return
        try:
            await self._app(scope, receive, with_headers)
        except Exception as err:
            self._tell("".join(traceback.format_exception(err)))
            if not started:
                sorry = JSONResponse({"problem": messages.UNEXPECTED.as_json()}, 500)
                await sorry(scope, receive, with_headers)


async def _body(request: Request) -> bytes | None:
    """None if it is too big. It is still read, up to a point, so that the reply arrives."""
    data = b""
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > 50 * MAX_BODY_BYTES:
            return None
        if size <= MAX_BODY_BYTES:
            data += part
    return data if size <= MAX_BODY_BYTES else None


async def _asked[T: BaseModel](request: Request, model: type[T]) -> T:
    data = await _body(request)
    if data is None:
        raise Refused(messages.too_long(None))
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise Refused(messages.BAD_REQUEST) from None


def create_app(workshop: Workshop, port: int) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await run_in_threadpool(workshop.close)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(OnlyThisPage, port=port, tell=workshop.tell)

    @app.exception_handler(Refused)
    async def refused(request: Request, err: Refused) -> JSONResponse:
        state = await run_in_threadpool(workshop.state)
        return JSONResponse({"problem": err.message.as_json(), **state}, 400)

    def static(name: str, kind: str) -> Callable[[], Response]:
        def send() -> Response:
            return Response((STATIC / name).read_bytes(), media_type=kind)

        return send

    app.get("/")(static("index.html", "text/html"))
    app.get("/app.js")(static("app.js", "text/javascript"))
    app.get("/style.css")(static("style.css", "text/css"))
    app.get("/icon.svg")(static("icon.svg", "image/svg+xml"))

    @app.get("/api/state")
    def state() -> dict[str, Any]:
        return workshop.state()

    @app.get("/api/sound")
    def sound() -> dict[str, bool]:
        return {"working": workshop.sound_works()}

    @app.post("/api/check")
    async def check(request: Request) -> dict[str, Any]:
        asked = await _asked(request, CheckAsked)
        return await run_in_threadpool(workshop.check, asked.text, asked.name)

    @app.post("/api/make")
    async def make(request: Request) -> dict[str, Any]:
        asked = await _asked(request, MakeAsked)
        await run_in_threadpool(
            workshop.make, asked.check, without_missing_sound=asked.without_missing_sound
        )
        return await run_in_threadpool(workshop.state)

    @app.post("/api/cancel")
    def cancel() -> dict[str, Any]:
        workshop.cancel()
        return workshop.state()

    @app.post("/api/clear")
    def clear() -> dict[str, Any]:
        workshop.clear()
        return workshop.state()

    @app.get("/api/deck/{job_id}")
    def deck(job_id: str) -> Response:
        found = workshop.finished_deck(job_id)
        if found is None:
            return JSONResponse({"problem": messages.CHECK_AGAIN.as_json()}, 404)
        path, name = found
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    return app


def listen(port: int) -> socket.socket:
    """A socket only this computer can reach. Raises OSError if the port is taken."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((ADDRESS, port))
        sock.listen(64)  # now, or a second copy could take the same port
    except OSError:
        sock.close()
        raise
    return sock


def server_for(app: FastAPI) -> uvicorn.Server:
    """`proxy_headers` would let a request say it came from somewhere else."""
    return uvicorn.Server(
        uvicorn.Config(
            app, log_level="warning", access_log=False, proxy_headers=False, server_header=False
        )
    )


def open_browser(url: str) -> None:
    """In Windows if this is WSL. Best effort: the address is printed as well."""
    try:
        if "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower():
            # Windows needs up to a second to notice a new address, so wait until it answers.
            wait = ["--retry", "10", "--retry-connrefused", "--retry-delay", "1"]
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                _run_in_windows("curl.exe", "-s", "-o", "NUL", *wait, url)
            _run_in_windows("cmd.exe", "/c", "start", "", url)
            return
    except (OSError, subprocess.SubprocessError):
        pass
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        webbrowser.open(url)


def _run_in_windows(program: str, *args: str) -> None:
    subprocess.run(
        [shutil.which(program) or f"/mnt/c/Windows/System32/{program}", *args],
        cwd="/mnt/c",
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=20,
        check=False,
    )
