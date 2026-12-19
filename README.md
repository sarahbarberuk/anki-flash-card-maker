# Anki flash card maker (Russian)

Turns pasted Russian text into Anki cards for a beginner Russian learner. It finds each word's
base form (lemma) with pymorphy3, drops stopwords and people's names, and looks the lemmas up in
a local SQLite copy of English Wiktionary's Russian entries (stress marks, glosses, aspect
partners, etymology).

This is phase 1 of 5: the command line tool and the dictionary database. Example sentences,
audio, `.apkg` export and a web app come later (see the roadmap in `CLAUDE.md`).

## Run it

Requires [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for you.

```sh
uv sync
```

Get the Russian dump from kaikki.org (about 950 MB) into `data/raw/`, then build the database
(about 20 seconds, 16 MB):

```sh
mkdir -p data/raw
curl -o data/raw/kaikki.org-dictionary-Russian.jsonl \
  https://kaikki.org/dictionary/Russian/kaikki.org-dictionary-Russian.jsonl
uv run ankimaker build-db data/raw/kaikki.org-dictionary-Russian.jsonl
```

List the lemma candidates in a text (from stdin or a file). Ambiguous words are flagged with
every option:

```sh
echo "Мы стали делать замок" | uv run ankimaker lemmas
uv run ankimaker lemmas text.txt --context      # also show the first sentence
```

Other flags: `--keep-stopwords`, `--keep-names`.

Look a lemma up in the database (stress marks and ё/е in the input don't matter):

```sh
uv run ankimaker lookup замок
```

Tests and checks: `uv run pytest`, `uv run ruff check`, `uv run mypy src`.

## Documentation

- [`docs/decisions.md`](docs/decisions.md): every design decision, with reasons and alternatives.
- [`docs/data-notes.md`](docs/data-notes.md): what the Wiktionary data contains, with counts and known issues.

## Attribution

The dictionary data comes from [Wiktionary](https://en.wiktionary.org), the free dictionary, and
is licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). It was
extracted from the Wiktionary dump by [kaikki.org](https://kaikki.org) using
[wiktextract](https://github.com/tatuylonen/wiktextract) by Tatu Ylonen.

`tests/fixtures/kaikki_sample.jsonl` contains unmodified Wiktionary entries, which stay under
that licence. Etymologies, glosses and stress marks shown by this tool are Wiktionary's words, not
this project's.
