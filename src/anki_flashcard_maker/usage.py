"""The monthly spending limits, and the record they are checked against (D50, D55, D56).

The Anthropic and Azure clients call `UsageLedger.reserve` right before every request, so the
command line and the web app cannot go around it. The record and the settings are in the user's
home folder: the same ones whatever folder the program runs from. If either can't be trusted,
`reserve` raises and nothing is sent.
"""

from __future__ import annotations

import calendar
import math
import os
import sqlite3
import tempfile
import tomllib
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

USAGE_PATH = Path.home() / ".local/state/ankimaker/usage.sqlite"
SETTINGS_PATH = Path.home() / ".config/ankimaker/settings.toml"

# "anthropic" is counted in millionths of a US dollar, "azure" in characters.
Service = Literal["anthropic", "azure"]

_VERSION = 1
_SCHEMA = f"""
CREATE TABLE usage (
    id      INTEGER PRIMARY KEY,
    month   TEXT NOT NULL,  -- UTC, "2027-01"
    service TEXT NOT NULL CHECK (service IN ('anthropic', 'azure')),
    amount  INTEGER NOT NULL CHECK (amount >= 0),
    at      TEXT NOT NULL
) STRICT;
PRAGMA user_version = {_VERSION};
"""
# Another run may be holding the record for a moment.
_LOCK_SECONDS = 30.0


class SpendingError(Exception):
    """Nothing may be sent."""


class MonthlyLimitReached(SpendingError):
    """The next request could go past this month's limit."""


class UsageRecordError(SpendingError):
    """The usage record or the settings can't be trusted."""


@dataclass(frozen=True)  # not slots: load_limits reads the defaults from the class
class Limits:
    anthropic_usd: float = 1.00
    azure_characters: int = 400_000

    def of(self, service: Service) -> int:
        if service == "azure":
            return self.azure_characters
        return round(self.anthropic_usd * 1_000_000)


# The most the settings file can ask for, so that a slip such as an extra zero can't get
# through. Azure's free tier is 500,000.
MAX_LIMITS = Limits(anthropic_usd=5.00, azure_characters=450_000)


def load_limits() -> Limits:
    """The limits in the settings file, or the defaults if there is no file. A mistake in the
    file is an error, never a reason to use the defaults or a lower limit."""
    try:
        data = tomllib.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Limits()
    except (OSError, ValueError) as err:
        raise UsageRecordError(f"can't read the settings in {SETTINGS_PATH}: {err}") from None
    limits = data.pop("monthly_limits", {})
    problem = f"in the settings in {SETTINGS_PATH}, "
    if data or not isinstance(limits, dict):
        raise UsageRecordError(problem + "only a [monthly_limits] section is allowed")
    if unknown := limits.keys() - {"anthropic_usd", "azure_characters"}:
        raise UsageRecordError(problem + f"these names are unknown: {', '.join(sorted(unknown))}")
    usd = limits.get("anthropic_usd", Limits.anthropic_usd)
    chars = limits.get("azure_characters", Limits.azure_characters)
    if type(usd) not in (int, float) or not math.isfinite(usd) or usd < 0:
        raise UsageRecordError(problem + "anthropic_usd must be a number of dollars, 0 or more")
    if type(chars) is not int or chars < 0:
        raise UsageRecordError(problem + "azure_characters must be a whole number, 0 or more")
    if usd > MAX_LIMITS.anthropic_usd:
        raise UsageRecordError(
            problem + f"anthropic_usd is {usd:g}, but the most this app allows is "
            f"${MAX_LIMITS.anthropic_usd:.2f} a month. Nothing is sent until it is lowered"
        )
    if chars > MAX_LIMITS.azure_characters:
        raise UsageRecordError(
            problem + f"azure_characters is {chars:,}, but the most this app allows is "
            f"{MAX_LIMITS.azure_characters:,} a month. Nothing is sent until it is lowered"
        )
    return Limits(float(usd), chars)


def limits_text() -> str:
    """One line for the user: the limits, and the settings file they come from."""
    found = SETTINGS_PATH.exists()
    limits = load_limits()
    source = "settings file:" if found else "the defaults: no settings file found at"
    return (
        f"Monthly limits: {_dollars(limits.of('anthropic'))} for Anthropic, "
        f"{limits.azure_characters:,} characters for Azure ({source} {SETTINGS_PATH})"
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _dollars(millionths: int) -> str:
    places = 2 if millionths % 10_000 == 0 and millionths else 4
    return f"${millionths / 1_000_000:.{places}f}"


def _create(path: Path) -> None:
    """Make an empty record. It appears complete or not at all, so a second run starting now
    never sees half of one, and an empty file is always damage."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        new = Path(folder) / "usage.sqlite"
        with closing(sqlite3.connect(new)) as con:
            con.executescript(_SCHEMA)
        with suppress(FileExistsError):  # another run made it first
            os.link(new, path)


@contextmanager
def _open(*, write: bool) -> Iterator[sqlite3.Connection]:
    """The record, checked for damage. Any trouble is a UsageRecordError."""
    path = USAGE_PATH
    try:
        if write and not os.path.lexists(path):
            _create(path)
        mode = "rw" if write else "ro"
        uri = f"{path.absolute().as_uri()}?mode={mode}"
        with closing(
            sqlite3.connect(uri, uri=True, timeout=_LOCK_SECONDS, isolation_level=None)
        ) as con:
            if con.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("it is damaged")
            if con.execute("PRAGMA user_version").fetchone() != (_VERSION,):
                raise sqlite3.DatabaseError("it is not a usage record of this version")
            yield con
    except (sqlite3.Error, OSError) as err:
        raise UsageRecordError(
            f"can't use the usage record {path} ({err}), so nothing was sent. If it can't be "
            "repaired, check this month's usage with Anthropic and Azure before deleting it: "
            "deleting it starts the count again from zero"
        ) from None


class UsageLedger:
    """What has been used this month, shared by every run on this computer."""

    def _used(self, con: sqlite3.Connection, service: Service, month: str) -> int:
        row = con.execute(
            "SELECT coalesce(sum(amount), 0) FROM usage WHERE service = ? AND month = ?",
            (service, month),
        ).fetchone()
        return int(row[0])

    def _this_month(self, con: sqlite3.Connection) -> datetime:
        """The time now. Raises if the record already has a later month: then the clock is
        wrong now, or was, and this month's total can't be trusted."""
        # Read before the clock, so an entry another run makes at the turn of the month
        # can't look like one from the future.
        latest = con.execute("SELECT max(month) FROM usage").fetchone()[0]
        now = _now()
        if latest is not None and latest > f"{now:%Y-%m}":
            raise UsageRecordError(
                f"the usage record {USAGE_PATH} has an entry for {_month_name(latest)}, but this "
                f"computer's clock says it is {_month_name(f'{now:%Y-%m}')}, so nothing was sent: "
                "this month's usage can't be known. If the clock is wrong, put it right and try "
                "again. If it is right, it was wrong when that entry was made: check this "
                "month's usage with Anthropic and Azure before deleting the record, because "
                "deleting it starts the count again from zero"
            )
        return now

    def used(self, service: Service) -> int:
        if not os.path.lexists(USAGE_PATH):
            return 0
        with _open(write=False) as con:
            return self._used(con, service, f"{self._this_month(con):%Y-%m}")

    def left(self, service: Service) -> int:
        """What this month's limit still allows."""
        return max(0, load_limits().of(service) - self.used(service))

    def require(self, service: Service, amount: int) -> None:
        """Raise SpendingError if `reserve` would refuse this amount now. Records nothing."""
        limit = load_limits().of(service)
        used = self.used(service)
        if used + amount > limit:
            raise MonthlyLimitReached(_limit_message(service, used, limit, _now()))

    def reserve(self, service: Service, amount: int) -> int:
        """Record `amount`, the most the next request could use, before it is sent. Returns the
        entry, for `settle`. Raises SpendingError if the request must not be sent."""
        limit = load_limits().of(service)
        with _open(write=True) as con:
            # Takes the write lock before reading, so no other run can add to the total between
            # the check and the entry.
            con.execute("BEGIN IMMEDIATE")
            now = self._this_month(con)  # after any wait, which could pass midnight
            month = f"{now:%Y-%m}"
            used = self._used(con, service, month)
            if used + amount > limit:
                con.execute("ROLLBACK")
                raise MonthlyLimitReached(_limit_message(service, used, limit, now))
            entry = con.execute(
                "INSERT INTO usage (month, service, amount, at) VALUES (?, ?, ?, ?)",
                (month, service, amount, now.isoformat(timespec="seconds")),
            ).lastrowid
            con.execute("COMMIT")
        assert entry is not None
        return entry

    def settle(self, entry: int, amount: int) -> None:
        """Correct an entry to what the request really used. If that can't be written, the
        larger amount stays."""
        with suppress(UsageRecordError), _open(write=True) as con:
            con.execute("UPDATE usage SET amount = ? WHERE id = ?", (amount, entry))


def _month_name(month: str) -> str:
    """ "2027-01" as "January 2027"."""
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def _next_month(now: datetime) -> str:
    return f"1 {calendar.month_name[now.month % 12 + 1]}"


def limits_end() -> str:
    """The day the count starts again, such as "1 February"."""
    return _next_month(_now())


def _limit_message(service: Service, used: int, limit: int, now: datetime) -> str:
    until = _next_month(now)
    if service == "azure":
        what = f"Azure limit of {limit:,} characters has been reached ({used:,} used)"
        kept = "Finished clips are kept. --no-audio makes cards without sound"
    else:
        what = f"Anthropic limit of {_dollars(limit)} has been reached ({_dollars(used)} used)"
        kept = "Finished sentences are kept. --no-ai makes cards without AI"
    return f"this month's {what}, so nothing more will be sent until {until}. {kept}"


def usage_text() -> str:
    """One line for the user: this month's usage against the limits."""
    ledger, limits = UsageLedger(), load_limits()
    return (
        f"This month so far: Anthropic {_dollars(ledger.used('anthropic'))} of "
        f"{_dollars(limits.of('anthropic'))}; Azure {ledger.used('azure'):,} of "
        f"{limits.azure_characters:,} characters"
    )
