# Design decisions

Each entry gives the decision, why it was made, and the alternatives considered.
Newest entries go at the bottom. A decision that changes later is marked superseded, not deleted.

## D1. Use the English Wiktionary's Russian entries (kaikki.org) as the dictionary source
- **Date:** 2026-12-19
- **Decision:** Load `kaikki.org/dictionary/Russian` (English Wiktionary, Russian-language entries).
- **Why:** The learner is a beginner, so etymologies and glosses in English are readable. The entries mark stress clearly (in `canonical` forms) and tag aspect partners `perfective`/`imperfective`.
- **Alternatives:** The Russian Wiktionary (ru.wiktionary) extract. It has richer Russian-side data, but its definitions and etymologies are in Russian.

## D2. Store English glosses as well as the four core fields
- **Date:** 2026-12-19
- **Decision:** Besides stressed form, part of speech, etymology and aspect partners, store up to 5 non-form-of glosses per entry.
- **Why:** Cards need meanings. If they came from the LLM, that would break the rule that Wiktionary takes priority.
- **Alternatives:** Store only the four fields and get meanings from the LLM later.

## D3. Use uv and Python 3.12
- **Date:** 2026-12-19
- **Decision:** Manage the project with uv (installed with the official installer), using a uv-managed Python 3.12. The project is a `src/` layout with a hatchling build.
- **Why:** The system Python is 3.10. uv gives a lockfile, fast installs and a pinned interpreter without touching the system.
- **Alternatives:** `venv` + pip on the system Python 3.10. Poetry.

## D4. Keep ambiguous lemmas unresolved in phase 1
- **Date:** 2026-12-19
- **Decision:** A word counts as ambiguous when pymorphy3's parses give more than one *distinct* lemma (стали → стать / сталь). Every option is kept along with its sentence, and phase 2's LLM chooses between them. Several parses of the same lemma (замок) are not ambiguous.
- **Why:** Ambiguous cases are resolved by an LLM using context. Guessing by pymorphy's score would quietly pick the wrong word.
- **Alternatives:** Take pymorphy3's top-scored parse. Drop ambiguous words.

## D5. Dedupe ambiguous words under a combined key
- **Date:** 2026-12-19
- **Decision:** An unambiguous word is deduped by its lemma. An ambiguous word is deduped by the sorted set of its lemma options, so it stays separate from an unambiguous occurrence of one of those lemmas until it is resolved.
- **Why:** Merging стали into стать before the ambiguity is resolved could hide a сталь card.
- **Alternatives:** Merge it into the top-scored lemma. Merge it into every lemma option.

## D6. Use a hand-curated stopword list, matched on the lemma
- **Date:** 2026-12-19
- **Decision:** A frozenset in `stopwords.py` of about 100 very common function words (pronouns, prepositions, conjunctions, particles, быть), checked against lemmas. A candidate is dropped only if *all* of its lemma options are stopwords. `--keep-stopwords` turns the filter off.
- **Why:** The list is small, can be reviewed, and has no extra dependency. Matching on the lemma catches every inflected form.
- **Alternatives:** NLTK's Russian stopword list (an extra dependency, and it includes words a beginner should still learn). Cutting off by frequency.

## D7. One SQLite row per Wiktionary entry (word + POS + etymology)
- **Date:** 2026-12-19
- **Decision:** Tables `entry`, `sense` and `aspect_partner`, with lookup through a normalized `lookup_key` (lowercase, no stress marks, ё→е).
- **Why:** Homographs such as за́мок and замо́к have different stress and etymologies. Keeping them as separate rows under the same lemma lets one note show both (one note per base form). Normalizing the key means stress marks and ё/е in the input don't matter.
- **Alternatives:** One row per lemma with merged JSON. Full-text search (not needed for exact lemma lookup).

## D8. Test fixtures are real Wiktionary lines
- **Date:** 2026-12-19
- **Decision:** `tests/fixtures/kaikki_sample.jsonl` is made by pulling the real lines for the test words out of the downloaded dump.
- **Why:** This keeps "Wiktionary is the source" true even in tests, and it catches surprises in the real data.
- **Alternatives:** Hand-written minimal JSON (risks testing against a shape the real data doesn't have).

## D9. The TTS provider is undecided
- **Date:** 2026-12-19
- **Decision:** The roadmap and docs say "a TTS service (provider to be decided)". No provider-specific secrets are named.
- **Why:** The choice is deferred to phase 3.
- **Alternatives:** Committing to a provider now.

## D10. Names: package `anki_flashcard_maker`, CLI `ankimaker`
- **Date:** 2026-12-19
- **Decision:** The Python package is `anki_flashcard_maker` and the console script is `ankimaker`.
- **Why:** The names describe the tool, and the command is short to type.
- **Alternatives:** `ankiru`.

## D11. One card per lemma
- **Date:** 2026-12-19
- **Decision:** One card per lemma (base form). The card shows the form as it appeared in the text and the sentence it came from.
- **Why:** A card for every inflection would give near-duplicate cards (стал, стала, стали…).
- **Alternatives:** One card per word form. This may be revisited for irregular forms such as шёл (from идти).

## D12. Open question: one note or two for homographs with different stress
- **Date:** 2026-12-19
- **Status:** Open.
- **Question:** Should homographs that share a spelling but differ in stress and meaning (за́мок "castle" / замо́к "lock") get one note or two?
- **Current behaviour:** One note per lemma, with both entries as separate senses (see D7). The database keeps them as separate rows.

## D13. Keep rare pymorphy3 parses such as замок → замокнуть
- **Date:** 2026-12-19
- **Decision:** No score threshold is applied to pymorphy3 parses. замок is ambiguous between замок and замокнуть (past tense, score 0.14), just as стали is between стать and сталь (сталь scores 0.025). Both are passed to the LLM to resolve from the sentence (D4).
- **Why:** No single threshold separates real ambiguities from rare readings: the rare reading of замок outscores the genuine сталь reading of стали. A threshold would either drop сталь or keep замокнуть.
- **Alternatives:** A score threshold. Filter lemma options against the Wiktionary DB (not useful here, since замокнуть is a real word). Prefer nouns over verbs (arbitrary).

## D14. The fixture also covers знать, пять and the form-of entry стали
- **Date:** 2026-12-19
- **Decision:** `tests/fixtures/kaikki_sample.jsonl` holds every Russian line for стать, сталь, стали, делать, сделать, идти, пойти, использовать, замок, знать and пять (18 lines, copied unmodified from the dump by `scripts/make_fixture.py`).
- **Why:** знать has English and German cognates and пять has a French one, so cognate extraction is tested on real data. стали, the замок verb and the пять verb are form-of-only entries, so the loader's skip rule is tested too.
- **Alternatives:** Hand-written cognate templates (breaks D8). Testing against the full dump (too big for CI, and D8 says tests never need it).
