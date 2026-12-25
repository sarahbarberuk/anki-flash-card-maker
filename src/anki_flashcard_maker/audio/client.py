"""The Azure Speech backend, over its REST API (docs/decisions.md D36).

The key and region come from the environment, or from a `.env` file in the current directory,
at run time. The key is never logged, printed or put in an error. Tests replace the backend
with a fake (`TTSBackend`).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.request
from email.message import Message
from typing import IO, Protocol

from dotenv import find_dotenv, load_dotenv

from anki_flashcard_maker.audio.ssml import billable_chars
from anki_flashcard_maker.usage import UsageLedger

DEFAULT_VOICE = "ru-RU-SvetlanaNeural"
OUTPUT_FORMAT = "audio-24khz-48kbitrate-mono-mp3"
F0_REQUESTS_PER_MINUTE = 20
TIMEOUT_SECONDS = 60

# URLError, timeouts and dropped connections are OSErrors; a reply cut short is an HTTPException.
NETWORK_ERRORS = (OSError, http.client.HTTPException)

CREDENTIALS_HINT = (
    "set AZURE_SPEECH_KEY and AZURE_SPEECH_REGION in .env or the environment "
    "(for decks, --no-audio makes cards without sound)"
)


class TTSCredentialsError(Exception):
    """No key or region, or Azure rejected them."""


class TTSRefused(Exception):
    """Azure cannot serve further requests (quota used up, access denied, unreachable):
    stop this run. Clips already made are cached, so running again continues."""


class TTSRateLimited(Exception):
    """HTTP 429. `retry_after` is in seconds, if Azure gave it."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("rate limited (HTTP 429)")
        self.retry_after = retry_after


class TTSVoiceRejected(Exception):
    """Azure has no such voice, so no clip in it can be made (D44)."""


class TTSRequestFailed(Exception):
    """This one request gave no audio."""


def choose_voice(flag: str | None) -> str:
    """The voice to use (D41): --voice, else AZURE_SPEECH_VOICE from the environment or .env,
    else the default."""
    if not flag:
        load_dotenv(find_dotenv(usecwd=True))
    voice = flag or os.environ.get("AZURE_SPEECH_VOICE", "").strip() or DEFAULT_VOICE
    if not re.fullmatch(r"ru-RU-[A-Za-z0-9:.-]+", voice):
        raise ValueError(f"not a Russian Azure voice (such as {DEFAULT_VOICE}): {voice}")
    return voice


class TTSBackend(Protocol):
    # Pacing limit for this service; None means no pacing.
    requests_per_minute: int | None

    def synthesize(self, ssml: str) -> bytes:
        """Return the MP3 for one SSML document."""
        ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key header to another host, so it is an error instead."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        return None


def _open(request: urllib.request.Request) -> bytes:
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        data: bytes = response.read()
    return data


def _retry_after(headers: Message | None) -> float | None:
    value = headers.get("Retry-After") if headers is not None else None
    return float(value) if value and value.isdigit() else None


class AzureBackend:
    requests_per_minute: int | None = F0_REQUESTS_PER_MINUTE

    def __init__(self) -> None:
        self._credentials: tuple[str, str] | None = None
        self._voices: frozenset[str] | None = None  # read once, after the first HTTP 400

    def _get_credentials(self) -> tuple[str, str]:
        if self._credentials is None:
            # override=False (the default): a variable already set in the environment wins.
            load_dotenv(find_dotenv(usecwd=True))
            key = os.environ.get("AZURE_SPEECH_KEY", "").strip()
            region = os.environ.get("AZURE_SPEECH_REGION", "").strip().lower()
            if not key or not region:
                raise TTSCredentialsError(f"no Azure Speech credentials: {CREDENTIALS_HINT}")
            if not re.fullmatch(r"[a-z0-9]+", region):
                raise TTSCredentialsError(
                    "AZURE_SPEECH_REGION must be a region name such as westeurope, not a URL"
                )
            if not re.fullmatch(r"[\x21-\x7e]+", key):
                raise TTSCredentialsError("AZURE_SPEECH_KEY contains spaces or odd characters")
            self._credentials = (key, region)
        return self._credentials

    def _is_unknown_voice(self, voice: str) -> bool:
        """Whether Azure's list of voices lacks this one. False if the list can't be read."""
        if self._voices is None:
            key, region = self._get_credentials()
            request = urllib.request.Request(
                f"https://{region}.tts.speech.microsoft.com/cognitiveservices/voices/list",
                headers={"Ocp-Apim-Subscription-Key": key, "User-Agent": "ankimaker"},
            )
            try:
                listed = json.loads(_open(request))
                self._voices = frozenset(str(v["ShortName"]) for v in listed)
            except (*NETWORK_ERRORS, ValueError, TypeError, KeyError):
                self._voices = frozenset()
        return bool(self._voices) and voice not in self._voices

    def synthesize(self, ssml: str) -> bytes:
        key, region = self._get_credentials()
        request = urllib.request.Request(
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
            data=ssml.encode("utf-8"),
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
                "User-Agent": "ankimaker",
            },
            method="POST",
        )
        # Counted before sending and never taken back: whether a failed request was charged
        # can't be known (D55).
        UsageLedger().reserve("azure", billable_chars(ssml))
        try:
            audio = _open(request)
        except urllib.error.HTTPError as err:
            if err.code == 401:
                raise TTSCredentialsError(
                    f"Azure rejected the key for this region (HTTP 401): {CREDENTIALS_HINT}"
                ) from None
            if err.code == 403:
                raise TTSRefused(
                    "Azure refused (HTTP 403): the monthly quota may be used up"
                ) from None
            if err.code == 429:
                raise TTSRateLimited(_retry_after(err.headers)) from None
            voice = re.search(r'<voice name="([^"]*)"', ssml)
            if err.code == 400 and voice and self._is_unknown_voice(voice[1]):
                raise TTSVoiceRejected(
                    f"Azure has no voice named {voice[1]} in region {region}"
                ) from None
            raise TTSRequestFailed(f"HTTP {err.code}") from None
        except NETWORK_ERRORS:
            raise TTSRefused(
                "could not reach Azure: check the network and AZURE_SPEECH_REGION"
            ) from None
        if not audio:
            raise TTSRequestFailed("empty reply")
        return audio
