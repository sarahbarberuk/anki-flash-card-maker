# Anki flash card maker (Russian)
Turns pasted Russian text into Anki cards for a beginner Russian learner.

## Code style
- Idiomatic, fully typed Python (3.12, `mypy --strict`, ruff). The web page is plain HTML, CSS and
  JavaScript with no build step (D49).
- Python is managed with uv; tests use pytest. Run: `uv run pytest`, `uv run ruff check`, `uv run mypy src`.
- Python package: `anki_flashcard_maker` (in `src/`). CLI command: `ankimaker`.

## Data rules (non-negotiable)
- Wiktionary data takes priority over the LLM. The LLM chooses between ambiguous parses and
  never overrides a Wiktionary field. Exception, by the learner's choice (docs/decisions.md
  D33): every card's example sentence and its translation are AI-written, and Wiktionary
  examples are not used on cards.
- Never invent cognates or etymologies. Etymology comes only from Wiktionary's
  etymology_text. If there is none, show nothing.
- One note per base form (lemma). Homographs that share a lemma (e.g. за́мок / замо́к)
  go on the same note as separate senses, not on separate notes.
- Stress marks come from Wiktionary, never guessed. AI sentences carry no stress marks.
- An ambiguous word is resolved by the LLM per occurrence, from its sentence, then the stopword
  and name filters run again on the chosen lemma (D32). With `--no-ai` or
  on an invalid answer it takes pymorphy3's top-scored reading and the note is tagged
  `ambiguous` (D24). Words with no Wiktionary entry get no card; they are listed instead.
- AI calls are batched, every valid result is cached locally, each run has a hard call cap, and
  tests never call the real API (D34).
- Audio stress comes from Wiktionary's IPA (D36, D37), never from guessed spelling rules. Clips are
  cached, each run has a character cap (D39), and tests never call Azure.
- Don't change the note type's ID, fields or template name: existing cards would lose their review
  progress (D40). Check with `uv run --group integration pytest tests/test_reimport.py`.
- After changing the card template, run the browser tests too: `uv run --group integration pytest`
  runs everything. CI does the same and fails on any skipped test (D43).

## Web app rules (D48–D54, D59)
- Listen on 127.0.0.1 only. A password is required before anyone else can reach it.
- API keys never reach the browser. Monthly limits are enforced by the app for the command line and the
  page alike, are on by default, and can't be changed from the page. Anything that sends a paid request
  must call `UsageLedger.reserve` (`usage.py`) first, retries included (D55).
- A new voice is a subclass of `VoiceService` (`audio/voice.py`); deck making doesn't change. Azure's clip file names must
  never change, or every clip is paid for again (D57).
- Never make a deck with missing sound unless the user has explicitly agreed to it for that deck.
- Never make a deck with missing sentences, except with `--no-ai`. If the AI fails or a limit or cap stops it, there is no deck;
  a word with no valid sentence is left out and listed (D58).
- Save a deck under a temporary name in its folder and swap it in. Check every folder before paying for anything (D58).
- Every request goes through `OnlyThisPage` (`web/server.py`), so other websites can't use the app (D59).
- Check sends, records and writes nothing. A deck never uses more than Check showed (D59).
- The page shows only messages from `web/messages.py`, never an error's own text. Details go to the terminal, without keys.
- The page must work on a phone and make sense to someone who isn't technical, errors included.

## Testing rules
- Write the test first and show it failing for the right reason before changing the code.
- Don't weaken or delete an existing test without telling the user why.
- Before calling a feature done, break it on purpose in a few ways and show that the tests catch it.
- Say plainly what hasn't been verified. Never report something as working if you only checked that
  the code ran.

## Secrets
- Secrets (ANTHROPIC_API_KEY, AZURE_SPEECH_KEY, app password) live in `.env` only.
  `.env` is gitignored; commit `.env.example` with empty values. Never log secrets.

## Design decisions
- Record every design decision in `docs/decisions.md`: the decision, the reason, and the
  alternatives considered. Add an entry whenever a decision is made or changed, in the same
  commit as the change it describes. Don't rewrite old entries; mark them superseded.

## Roadmap
1. Python CLI: tokenize, lemmatize (pymorphy3), filter stopwords, dedupe; kaikki → SQLite. (done)
2. .apkg export via genanki, Wiktionary data only (no AI, no audio): `ankimaker deck`. (done)
3. AI via Anthropic API (Haiku model): resolve ambiguous lemmas, example sentences. (done)
4. Audio via Azure Speech (free F0 tier). (done; phones and sentence stress still to be checked, issue #6)
5. Web app, on this computer only: one page served by FastAPI. Spec: `docs/phase5-spec.md`. (done, D59)
   Later: let the learner in from their own device, with a password.

## Data
- Raw kaikki JSONL goes in `data/raw/` and the built DB at `data/ru_wiktionary.sqlite`. Both are gitignored.
- Tests never need the full dump; they use `tests/fixtures/kaikki_sample.jsonl`.
