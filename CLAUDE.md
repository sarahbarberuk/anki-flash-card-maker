# Anki flash card maker (Russian)
Turns pasted Russian text into Anki cards for a beginner Russian learner.

## Code style
- Idiomatic, fully typed Python (3.12, `mypy --strict`, ruff) and TypeScript (`strict: true`).
- Python is managed with uv; tests use pytest. Run: `uv run pytest`, `uv run ruff check`, `uv run mypy src`.
- Python package: `anki_flashcard_maker` (in `src/`). CLI command: `ankimaker`.

## Data rules (non-negotiable)
- Wiktionary data takes priority over the LLM. The LLM fills gaps (example sentences,
  choosing between ambiguous parses) and never overrides a Wiktionary field.
- Never invent cognates or etymologies. Etymology comes only from Wiktionary's
  etymology_text. If there is none, show nothing.
- One note per base form (lemma). Homographs that share a lemma (e.g. за́мок / замо́к)
  go on the same note as separate senses, not on separate notes.
- Stress marks come from Wiktionary, never guessed.

## Secrets
- Secrets (ANTHROPIC_API_KEY, TTS service credentials, app password) live in `.env` only.
  `.env` is gitignored; commit `.env.example` with empty values. Never log secrets.

## Design decisions
- Record every design decision in `docs/decisions.md`: the decision, the reason, and the
  alternatives considered. Add an entry whenever a decision is made or changed, in the same
  commit as the change it describes. Don't rewrite old entries; mark them superseded.

## Roadmap
1. Python CLI: tokenize, lemmatize (pymorphy3), filter stopwords, dedupe; kaikki → SQLite.  ← current
2. Example sentences via Anthropic API (Haiku model).
3. Audio via a TTS service (provider to be decided).
4. .apkg output via genanki.
5. Next.js + FastAPI on Vercel Hobby: password login, daily card limit.

## Data
- Raw kaikki JSONL goes in `data/raw/` and the built DB at `data/ru_wiktionary.sqlite`. Both are gitignored.
- Tests never need the full dump; they use `tests/fixtures/kaikki_sample.jsonl`.
