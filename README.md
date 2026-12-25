# Anki flash card maker (Russian)

Turns pasted Russian text into Anki cards for a beginner Russian learner. It finds each word's
base form (lemma) with pymorphy3, drops stopwords and people's names, and looks the lemmas up in
a local SQLite copy of English Wiktionary's Russian entries (stress marks, glosses, aspect
partners, etymology).

AI (Claude Haiku) resolves ambiguous words and writes an example sentence for every card, and Azure Speech
adds the sound. Use it from a web page on your own computer, or from the command line.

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

Make an Anki deck (`.apkg`) from a text, one note per lemma, then import it in Anki with
File → Import:

```sh
uv run ankimaker deck text.txt -o russian.apkg --deck-name "Russian"
```

The front shows a part-of-speech badge (v / n / adj / adv), the stressed word and, for verbs,
both aspects (impf / pf) and the я / ты / они present forms of the imperfective, plus an
AI-written example sentence (5–12 words, basic vocabulary, no stress marks). The back opens
with a collapsed "Etymology" section: every meaning, then either the parts the word is built
from (на- + ходи́ть, each with its own meanings) or its ancestor chain (← Proto-Slavic *znati
← …), and English/French/German cognates. Below it the front is repeated with the answer (the first
meaning of each entry, e.g. "castle / lock") and the example's English translation. Everything
except the example sentence and its translation comes from Wiktionary. Decks made before the
current note type (v3) used an older one: delete those cards before importing a new deck. Words
whose base form is ambiguous (стали: стать or сталь) are resolved by the AI from the sentence
they appear in and tagged `ai-resolved-ambiguity`; if the AI is off or gives an invalid answer they use
pymorphy3's most likely reading and are tagged `ambiguous`, so you can check them in the
browser. Words with no Wiktionary entry get no card and are listed at the end. Importing again
updates existing cards instead of duplicating them. `--keep-stopwords` and `--keep-names` work as for `lemmas`.

### The web page

Set up the keys first (see AI setup and Audio below). Then:

```sh
uv run ankimaker web
```

It opens in your browser, in Windows if you use WSL. If it doesn't, go to <http://localhost:8765>. Leave the
terminal open while you use it, and press Ctrl-C there to stop it.

1. Paste a text (up to 3,000 characters) and press **Check the text**. This is free. It shows the cards, how long they take, and
   the most the deck could use of this month's limits.
2. Press **Make the deck**. You can close the page: the deck goes on being made, and is there when you come back.
   **Cancel** keeps what is finished, so next time is quicker.
3. Download the deck and open it in Anki.

- Only this computer can open the page, and other websites can't use it.
- A deck without some of its sound is made only if you tick a box to agree, because importing it removes the sound those
  cards already have.
- If something goes wrong, the page says what to do and the terminal shows the technical reason, without your keys.
- Opening the page asks Azure whether sound is working. That is free and uses no characters.
- The last deck is kept in `~/.local/state/ankimaker/web`. Choose another address with `--port`, or stop it opening a browser with
  `--no-browser`.

### Monthly spending limits

On by default: **$1.00 a month for Anthropic and 400,000 characters a month for Azure** (its free tier gives
500,000). Every command that sends anything obeys them, and they start again on the 1st (UTC). At a limit the
command stops with an error and writes no deck; finished clips and sentences are kept. `deck` ends by
showing the month's usage, and so does `--dry-run`.

- Failed and repeated requests count in full, because they may have been charged.
- Usage is recorded in `~/.local/state/ankimaker/usage.sqlite`. If it is damaged, nothing is sent. Don't delete it:
  that starts the count from zero.
- Anthropic is counted at 1.1 times its price, because an account set to US-only processing pays that.
- If the record has a later month than the computer's clock, nothing is sent until that is sorted out.
- To change a limit, create `~/.config/ankimaker/settings.toml`. If it has a mistake, nothing is sent. The most it can ask for
  is $5 and 450,000 characters. `deck` and `audio-sample` start by showing which settings file is in use, or that none was found.

  ```toml
  [monthly_limits]
  anthropic_usd = 1.00
  azure_characters = 400000
  ```

> **Reminder: check these yourself.** The app can't see your accounts, other uses of the same keys, or anything sent
> before it began counting. These settings are what stop a bill if its count is ever wrong:
>
> - [ ] **Anthropic Console, billing:** use prepaid credit, with **auto-reload off**.
> - [ ] **Azure portal, your Speech resource:** the pricing tier is **Free (F0)**, not Standard (S0).
> - [ ] Look at both again after changing a key, a plan or a resource.

### AI setup and cost controls

The `deck` command calls the Anthropic API (model `claude-haiku-5-5`). Put your key in `.env`
in the directory you run from (copy `.env.example`), or set `ANTHROPIC_API_KEY` in the
environment:

```sh
cp .env.example .env   # then fill in ANTHROPIC_API_KEY
```

- Work is batched: one call resolves all ambiguous words (up to 50 per call), then one call per
  50 notes writes the sentences. A text giving 89 notes needs three calls.
- Every valid result is cached in `data/ai_cache.sqlite` (`--ai-cache PATH` to move it), so
  running the same text again costs nothing. Rejected sentences are not cached; they are retried
  once in the same run.
- If the AI fails, or a limit or cap stops it, the command exits with an error and writes no deck; a file already there is
  left alone. Finished sentences are kept, so running it again continues.
- A word the AI gives no valid sentence for is left out of the deck and listed at the end. If it is already in Anki, importing
  the deck doesn't change its card.
- `--max-api-calls N` (default 10) is a hard cap per run.
- `--dry-run` prints the prompts and the exact JSON each call would send, the cache hits and the
  call count, then exits without calling the API or writing anything.
- `--no-ai` makes cards with no AI at all: no example sentence, ambiguous words take the top
  reading. No key is needed. **Importing that deck removes existing sentences and their sound from those notes if they
  are already in Anki.**

### Audio (Azure Speech)

Cards get a play button beside the word, one beside a verb's other form on the line below, and one beside the example
sentence. Each plays the word or sentence it is next to. Words are pronounced from Wiktionary's IPA; in sentences the voice chooses the stress.
Create a free (F0) Speech resource in the Azure portal, put its key and region (such as
`westeurope`) in `.env` as `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION`. Then `deck` adds audio by default:

- `--voice NAME`, or `AZURE_SPEECH_VOICE` in `.env`, sets the voice (default `ru-RU-SvetlanaNeural`).
- `--no-audio` makes cards without sound and needs no Azure key.
- `--dry-run` also shows the clips, the characters and the minimum time.
- If any sound can't be made, the command exits with an error and writes no deck; a file already there is left alone.
  Run it again to try again, or add `--allow-missing-sound` to make the deck without the missing sound. **Importing
  that deck removes existing sound from those notes if they are already in Anki.** A voice Azure doesn't have is always
  an error.
- Before anything is sent to the AI, `deck` checks that Azure answers, accepts the key and has the voice. This is free, and
  is skipped if every AI answer is already cached. It can't tell whether Azure's own free allowance is used up.
  It also stops there if the words alone would need more characters than `--max-tts-chars` or this month's limit allows.
- Before anything is sent, `deck` and `audio-sample` check that the folders they save to can be written to. The deck is saved
  under a temporary name in its folder and then swapped in, so a failed save never damages an existing deck.
- Clips are cached in `data/audio/`, so nothing is made twice. `--max-tts-chars N` (default 50,000)
  caps the characters sent per run; the free tier allows 500,000 a month and 20 requests a minute, so
  a first deck of 90 notes takes ten minutes or more.

**Adding audio, or changing the voice, for cards already in Anki:** run `deck` again on the same text and
import the new file, with "Update notes" and "Update note types" left at "If newer". Cards are updated in
place and keep their review progress. Only the notes in that file change. Importing a deck made with
`--no-audio` removes the sound from its notes. After changing the voice, Tools → Check Media
in Anki clears out the old files.

Sound plays only when a play button is clicked, whatever Anki's settings. Anki's replay key (R) does not
work for it. For sound that plays by itself, as Anki normally does, make the deck with `--autoplay`.
To switch cards already in Anki either way, make the deck again and import it.

To compare voices and check the stress before making a deck:

```sh
uv run ankimaker audio-sample --dry-run      # what would be sent, and how many characters
uv run ankimaker audio-sample                # built-in list, two voices, into audio-samples/
uv run ankimaker audio-sample замок "Он не может открыть замо́к." --voice ru-RU-DariyaNeural
```

Each word is read up to three ways: `plain` (the voice chooses the stress), `mark` (with a stress mark
in the text) and `ipa` (Wiktionary's pronunciation). The capital in the file name is the stressed
vowel: `02-замОк-Dmitry-ipa.mp3`. In a sentence, only words you mark are changed.

A database built before phase 4 has no pronunciations: run `build-db` again.

Tests and checks: `uv run pytest`, `uv run ruff check`, `uv run mypy src`. That skips two sets of tests
that need large packages: importing into a real Anki collection, and using the cards and the web page in a
browser. Run everything after changing the page, the card template, the fields or the audio:

```sh
uv run --group integration playwright install --only-shell chromium   # once
uv run --group integration pytest
```

GitHub Actions runs everything on each pull request, where a test that cannot run fails instead of
being skipped. It uses no keys and never calls Azure or Anthropic.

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
