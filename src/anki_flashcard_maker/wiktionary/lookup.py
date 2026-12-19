"""Read entries back out of the SQLite database built by `load.build_db`."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import TracebackType
from typing import Literal, Self, cast

from anki_flashcard_maker.normalize import lookup_key
from anki_flashcard_maker.wiktionary.models import (
    Ancestor,
    Aspect,
    AspectPartner,
    Cognate,
    Entry,
    PieForm,
    Relation,
)

DEFAULT_DB_PATH = Path("data/ru_wiktionary.sqlite")


class WiktionaryDB:
    """Read-only handle on the Wiktionary database."""

    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"Wiktionary database not found: {path} (run build-db)")
        self._con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def lookup(self, lemma: str) -> list[Entry]:
        """All entries for `lemma`, ignoring case, stress marks and ё/е.

        Homographs (за́мок / замо́к) come back as separate entries, in dump order.
        """
        rows = self._con.execute(
            "SELECT id, word, stressed, pos, etymology_number, etymology_text, aspect, "
            "ancestor_lang, ancestor_term FROM entry WHERE lookup_key = ? ORDER BY id",
            (lookup_key(lemma),),
        ).fetchall()
        return [self._entry(*row) for row in rows]

    def _entry(
        self,
        entry_id: int,
        word: str,
        stressed: str,
        pos: str,
        etymology_number: int | None,
        etymology_text: str | None,
        aspect: str | None,
        ancestor_lang: str | None,
        ancestor_term: str | None,
    ) -> Entry:
        def rows(sql: str) -> list[tuple[object, ...]]:
            return self._con.execute(sql, (entry_id,)).fetchall()

        return Entry(
            word=word,
            stressed=stressed,
            pos=pos,
            etymology_number=etymology_number,
            etymology_text=etymology_text,
            aspect=cast(Aspect | None, aspect),
            glosses=tuple(
                str(r[0]) for r in rows("SELECT gloss FROM sense WHERE entry_id = ? ORDER BY ord")
            ),
            aspect_partners=tuple(
                AspectPartner(str(r[0]), cast(Relation, r[1]))
                for r in rows(
                    "SELECT partner, relation FROM aspect_partner WHERE entry_id = ? ORDER BY ord"
                )
            ),
            cognates=tuple(
                Cognate(
                    str(r[0]),
                    str(r[1]),
                    cast(str | None, r[2]),
                    cast(str | None, r[3]),
                    cast(str | None, r[4]),
                )
                for r in rows(
                    "SELECT lang, term, alt, transliteration, gloss "
                    "FROM etymology_cognate WHERE entry_id = ? ORDER BY ord"
                )
            ),
            pie_forms=tuple(
                PieForm(str(r[0]), cast(Literal["root", "chain"], r[1]))
                for r in rows("SELECT form, kind FROM pie_form WHERE entry_id = ? ORDER BY ord")
            ),
            ancestor=(
                Ancestor(ancestor_lang, ancestor_term) if ancestor_lang and ancestor_term else None
            ),
        )
