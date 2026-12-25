# Design decisions

Each entry gives the decision, why it was made, and the alternatives considered.
Newest entries go at the bottom. A decision that changes later is marked superseded, not deleted.

## D1. Use the English Wiktionary's Russian entries (kaikki.org) as the dictionary source
- **Date:** 2026-12-19
- **Decision:** Load `kaikki.org/dictionary/Russian` (English Wiktionary, Russian-language entries).
- **Why:** The learner is a beginner, so etymologies and glosses in English are readable. The entries mark stress clearly (in `canonical` forms) and tag aspect partners `perfective`/`imperfective`.
- **Alternatives:** The Russian Wiktionary (ru.wiktionary) extract. It has richer Russian-side data, but its definitions and etymologies are in Russian.

## D2. Store English glosses as well as the four core fields
- **Status:** The 5-gloss cap is superseded by D28 (every gloss is stored).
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
- **Status:** Superseded by D24 until phase 3, then by D32 (the LLM resolves each occurrence).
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
- **Status:** Superseded by D36 (Azure Speech). Phase number changed by D23: TTS is now phase 4.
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
- **Status:** One card per lemma stands. Showing the seen form and source sentence is superseded by D27.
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
- **Status:** Extended by D17 (ёж) and D28 (находить, найти, ходить, на-).
- **Date:** 2026-12-19
- **Decision:** `tests/fixtures/kaikki_sample.jsonl` holds every Russian line for стать, сталь, стали, делать, сделать, идти, пойти, использовать, замок, знать and пять (18 lines, copied unmodified from the dump by `scripts/make_fixture.py`).
- **Why:** знать has English and German cognates and пять has a French one, so cognate extraction is tested on real data. стали, the замок verb and the пять verb are form-of-only entries, so the loader's skip rule is tested too.
- **Alternatives:** Hand-written cognate templates (breaks D8). Testing against the full dump (too big for CI, and D8 says tests never need it).

## D15. Store structured etymology from etymology_templates: en/fr/de cognates, PIE forms, oldest ancestor
- **Date:** 2026-12-19
- **Decision:** Alongside `etymology_text`, the loader stores three things read from the entry's `etymology_templates`, and only for entries that also have `etymology_text`:
  - **Cognates** (`etymology_cognate`): `cog` templates whose language code is exactly `en`, `fr` or `de`, with the term, alt form, transliteration and gloss as given. Old/Middle English or German (`ang`, `gmh`, `goh`) and `noncog` are not included.
  - **PIE forms** (`pie_form`): a `root` template with source `ine-pro` (kind `root`; several roots may follow in args 3, 4, …), and the `ine-pro` term of an `inh`/`inh+`/`der`/`bor`/`bor+` template whose first arg is `ru` (kind `chain`, e.g. *ǵnéh₃t for знать). Both kinds are kept because they differ: the root is *ǵneh₃-, the chain form is the reconstructed word.
  - **Oldest ancestor** (`entry.ancestor_lang`, `ancestor_term`): of the `inh`/`inh+`/`der`/`bor`/`bor+` templates from `ru`, the one with the oldest stage, ranked ine-pro > ine-bsl-pro/ine-sla-pro > sla-pro > orv/cu/zle-ort > any other language. A tie goes to the template listed first, because side notes (идти's *šьdlъ) come after the main chain. The language is stored as Wiktionary's code, not a guessed name.
- **Why:** Etymology is only ever what Wiktionary states (data rules), so nothing is inferred and an entry without `etymology_text` gets no structured etymology (one entry in the dump had cognate templates but no text, so this rule drops it). Full-dump counts: of 62,507 entries, 43,727 have etymology text, 1,257 have a PIE form (839 root, 678 chain), 13,093 have an ancestor (669 of them PIE) and 509 have an en/fr/de cognate (329 en, 176 de, 77 fr).
- **Alternatives:** Using only the `root` template (misses PIE words that appear only in the chain). Taking the last template in the chain as the oldest (wrong for идти). Showing all cognate languages (only en/fr/de are useful to a beginner Russian learner). Parsing `etymology_text` with regexes (fragile, and the templates are structured).

## D16. Headword stress, aspect and aspect partners come from `forms` tags
- **Date:** 2026-12-19
- **Decision:** The stressed form is the first `forms[]` item tagged `canonical`; if there is none (the verb стать), the current infinitive (not `dated`/`obsolete`) of the same word; otherwise the plain word. Verb aspect comes from that form's tags (both tags → `biaspectual`), falling back to the `impf`/`pf` text in `head_templates`. A partner is a form tagged only `perfective` or `imperfective` (plus `suppletive`/`semelfactive`) that is not the headword itself. `etymology_number` is read from a string ("1") as well as an int. Each sense keeps the last item of `glosses` (the specific sub-sense).
- **Why:** These are the shapes found in the real dump. Stress is never guessed: a word with no marked form stays unmarked.
- **Alternatives:** Reading the aspect only from `head_templates` text (works, but the tags are structured). Joining parent and child glosses ("parent: child"), which wastes the five-gloss limit on repeats.

## D17. Lookup reads a database opened read-only; ёж joins the fixture
- **Date:** 2026-12-19
- **Decision:** `WiktionaryDB` opens the SQLite file with `mode=ro` and raises `FileNotFoundError` (pointing at `build-db`) when it is missing. `lookup()` rebuilds the same `Entry` records the loader parses, in dump order. ёж is added to the fixture (19 lines, 15 usable entries; extends D14) so the ё/е match is tested on a real word.
- **Why:** Lookup never needs to write, and `sqlite3.connect` on a missing path would silently create an empty database. Returning the same `Entry` type from parser and lookup lets a test check the round trip.
- **Alternatives:** A writable connection (risk of altering the data). A separate lookup record type (duplicates fields).

## D18. Strip the "Etymology tree" page diagram from etymology_text
- **Date:** 2026-12-19
- **Decision:** `strip_etymology_tree` removes the diagram that the Wiktionary page UI leaves inside `etymology_text`: from a line that is exactly `Etymology tree` through the last `Russian <word>` line before the first prose line (a line of 7+ words, or one starting with an opener such as Inherited/Borrowed/From). Text before the diagram is kept. If no clean end is found the text is left unchanged.
- **Why:** The diagram is page chrome ("Etymology tree", "▲", lines like `Polish zamekbor.`), not etymology prose, and would show on a card. It affects 196 entries (e.g. the first замок noun). 192 are stripped. Four are left as they are because there is no clean boundary: Азербайджан, and смотреть, католик and Кюрасао where the prose is glued onto the last diagram line. Nothing else in the text is changed (no entry without the marker is touched), and no text is rewritten, so the rule that etymology comes only from `etymology_text` still holds.
- **Alternatives:** Leaving the artifact in (shows junk). Cutting everything up to "Inherited/Borrowed/From" (would also cut real prose that starts differently, such as "с- (s-) + …"). Splitting the glued lines by guessing (the user asked for only the UI text to be removed). Rebuilding the text from the templates (would invent wording).
- **Not handled:** two entries start with a "PIE word" box before the diagram. It is also page UI, but it is outside the diagram, so it stays.

## D19. CLI: three subcommands on argparse, text output only
- **Date:** 2026-12-19
- **Decision:** `ankimaker` has `lemmas [FILE] [--keep-stopwords]` (stdin if no file), `build-db JSONL [--out PATH]` and `lookup WORD [--db PATH]`, built on the standard library's `argparse`. `lemmas` prints one line per candidate (ambiguous ones flagged with every option and score), and adds the first sentence only with `--context`. `lookup` prints every entry for the lemma with glosses, aspect partners, etymology and structured etymology. A missing dump, a missing database or an unknown word prints an error to stderr and exits 1. `main(argv)` returns the exit code so tests call it directly.
- **Why:** No dependency is needed for three commands, and plain text is enough to inspect phase 1 data. `lookup` shows only what is stored, so no field is guessed or filled in.
- **Alternatives:** click or typer (an extra dependency for little gain). JSON output (not needed until a later phase consumes it).

## D20. Open question: how phase 5 gets Wiktionary data on Vercel Hobby
- **Date:** 2026-12-19
- **Status:** Closed by D48: the app runs locally and uses the local database.
- **Question:** The full database (62,507 entries, built from a 948 MB dump) may not fit in a Vercel Hobby function bundle. Which of these should phase 5 use?
  - **Local DB:** ship `data/ru_wiktionary.sqlite` with the backend. Simplest, and lookups stay offline, but it depends on the bundle size limit.
  - **Trimmed DB:** build a smaller database (for example only lemmas that fit a frequency list, or without glosses and etymology fields we don't show) and ship that.
  - **Per-word fetch from kaikki:** fetch each word from kaikki.org when needed. Nothing large to host, but it adds network latency and a runtime dependency on a third-party site, and it needs the same parsing code applied to one word's lines.
- **To check first:** the current Vercel Hobby function and bundle size limits. The built database is 16.5 MB (measured 2026-12-19), far smaller than the dump, so the local DB may well fit.

## D21. Phase 2 example sentences: Wiktionary first, AI as a fallback
- **Note:** Phase number changed by D23: example sentences are now phase 3.
- **Date:** 2026-12-19
- **Status:** Superseded by D33: every example sentence is AI-written and carries no label.
- **Decision:**
  - For each sense, use Wiktionary's short usage example when one exists: a `senses[].examples` item with `type` "example" that has a stress mark and an English translation. Quotations (`type` "quotation") are skipped.
  - Only when a sense has no such example, ask the LLM (Haiku) for a sentence, kept to basic vocabulary a beginner knows.
  - An AI sentence shows no stress marks, because stress comes only from Wiktionary (data rules). It is labelled unverified, so the learner can tell it from Wiktionary data.
  - The card also shows the original sentence from the source text, as in D11.
- **Why:** Wiktionary takes priority over the LLM, which only fills gaps (data rules). Short examples are the better fit for a beginner: of the usable entries, about 9,200 have a short example, and 17,915 of the 19,119 short examples have both stress and a translation (docs/data-notes.md). Quotations are longer and carry a source reference. AI sentences can be wrong, and stress marks the LLM adds would be guesses, so they are left off and labelled.
- **Alternatives:** AI sentences for every card (breaks the Wiktionary-first rule, and costs tokens for no gain where a good example exists). Including quotations (long, literary, hard for a beginner). Adding stress marks to AI sentences with a tool such as a stress dictionary (a guess, against the stress rule). Showing only the source sentence and no example (loses the sense-specific illustration).
- **To confirm:** whether the learner finds the short Wiktionary examples easy enough, whether the "unverified" label is wanted, and what counts as basic vocabulary (a word list, or the LLM's judgement).

## D22. Drop people's names, keep abbreviations and places
- **Date:** 2026-12-19
- **Decision:** A word is dropped when a top-scoring pymorphy3 parse is tagged `Name`, `Surn` or `Patr` (Дональд, Трамп, Эпштейн, Тодд, Бланш, Иван, Иванович). Parses that tie for the top score all count, because Тодд has 15 parses at 0.067 and its first one is not a name. Abbreviations and places (США, ФБР, Москва) and ordinary nouns (конгресс) are kept. `--keep-names` turns the filter off. The check runs before the stopword filter and ahead of ambiguity: if the top reading is a name, the word is dropped even when it has another lemma option. D19's `lemmas` command gains the flag.
- **Why:** A name is rarely worth a card for a beginner, and Wiktionary has no useful entry for most surnames. pymorphy3's tags are the only signal available without a name list.
- **Known cost:** pymorphy3 ranks a name reading highly for some ordinary words. Over 49,532 lowercase common words from the Wiktionary DB, 1,227 are dropped (863 if only the single first parse counted), for example кит, лев, мороз, лава, джем and бор. `--keep-names` is the escape. A word list of the false positives, or running the check after phase 2 resolves the reading from context (as for D4), could cut these.
- **Alternatives:** Looking only at the first parse (misses Тодд). Dropping a word if any parse is a name (far more false positives). A list of known names (needs maintenance and misses new ones). Letting the LLM decide in phase 2 (costs tokens for a cheap local check).

## D23. Roadmap reordered: Wiktionary-only .apkg export comes before AI and audio
- **Date:** 2026-12-19
- **Decision:** The phases are now: 1 CLI and database (done), 2 `.apkg` export with genanki
  using Wiktionary data only, 3 AI (resolving ambiguous lemmas, example sentences), 4 audio as
  an extension, 5 the web app. Where earlier entries (D4, D9, D13, D21, D22) say "phase 2" for
  the LLM, read phase 3; "phase 3" for TTS, read phase 4.
- **Why:** The learner can study real cards today. Wiktionary already gives stress, glosses,
  aspect partners and etymology, which is enough for a useful card; AI and audio add to it later.
- **Alternatives:** Keep AI as phase 2 (no cards until the LLM work is done). Build audio
  before AI.

## D24. Until phase 3, ambiguous words take pymorphy3's top-scored reading
- **Date:** 2026-12-19
- **Status:** Superseded by D32. The top reading and the `ambiguous` tag remain the fallback
  when the AI is off (`--no-ai`), capped, or gives an invalid answer.
- **Decision:** In the `deck` command, a word with several lemma options uses the option with
  the highest summed score (the first option). Its note is tagged `ambiguous` so the learner
  can find and check these cards. After choosing, the word is merged into the note of the same
  lemma (D5's combined key is kept only for the `lemmas` command), and it is dropped if the
  chosen lemma is a stopword (so для, может and уже no longer slip through, data-notes issue 2).
  If the chosen lemma has no Wiktionary entry, the word is skipped and listed (D26); the next
  option is not tried.
- **Why:** Cards are wanted before the LLM exists. The top reading is right for most words
  (стали → стать), and the tag keeps the guess visible instead of silent, which was D4's worry.
- **Alternatives:** Drop ambiguous words (loses common words such as стали). One note per
  option (adds cards for words that are not in the text, such as сталь). Fall back to the next
  option when the top one has no entry (more logic for a temporary rule).

## D25. `ankimaker deck`: one note type, one note per lemma, stable IDs
- **Status:** Partly superseded by D27: the front/back layout, the field list and the model ID.
  The command, one note per lemma, the headword rule, stable deck and note IDs, HTML escaping,
  language names and the attribution line stand.
- **Date:** 2026-12-19
- **Decision:** `ankimaker deck [FILE] [-o OUT] [--deck-name NAME] [--db PATH]` writes an
  `.apkg` with genanki. There is one note type ("ankimaker Russian") with one card. The front is
  the stressed lemma. The back shows, only when present: glosses, part of speech (with aspect),
  aspect partners, the forms seen and the source sentence (form in bold), etymology text, oldest
  ancestor, PIE forms and en/fr/de cognates. Homographs and POS splits of the same lemma go on
  one note: the front joins their distinct stressed forms (за́мок / замо́к), leaving out an
  unmarked form when a marked form of the same word is there (ста́ть, not ста́ть / стать, since
  the monosyllabic noun стать has no mark). Each field groups its content under each entry's
  stressed form and part of speech, and the separate part-of-speech field is left empty because
  the headings already name it. The model ID is a fixed constant, the deck ID is derived from
  the deck name, and each note's GUID comes from its lemma, so importing a new deck updates
  existing cards rather than duplicating them. Ancestor and cognate languages are shown by name
  for a short list of known codes and as the raw Wiktionary code otherwise. All text is
  HTML-escaped. The back ends with a small "Wiktionary, CC BY-SA 4.0" line for attribution.
- **Why:** One note per lemma is a data rule. Separate fields (not one pre-rendered back) keep
  the cards editable in Anki and let the template hide empty fields. Stable IDs make repeated
  imports safe. genanki is the standard library for writing `.apkg` files.
- **Alternatives:** Writing Anki's SQLite by hand (fragile). A CSV for Anki's importer (no
  styling or note type, and the learner must map fields). One pre-rendered Back field (simpler,
  but cannot be edited per field). Random IDs per run (duplicate cards on re-import).

## D26. Lemmas with no Wiktionary entry get no card and are listed
- **Date:** 2026-12-19
- **Decision:** When the chosen lemma has no entry in the database, no note is made. The
  `deck` command prints these words on stderr after writing the deck.
- **Why:** Every field on a card must come from Wiktionary (data rules); a card with only the
  bare word is not useful. Listing them lets the learner add them by hand.
- **Alternatives:** A card with only the lemma. Filling the card from the LLM (breaks the
  Wiktionary-first rule, and there is no LLM until phase 3).

## D27. Card design modelled on the learner's reference card
- **Date:** 2026-12-23
- **Decision:** The note type is replaced (supersedes D25's template and fields).
  - **Front:** a part-of-speech badge (verb `v`, noun `n`, adj `adj`, adv `adv`; nothing for any
    other POS; each distinct badge of the note's entries once); the stressed headword (D25 rule);
    for verbs, both aspects labelled, imperfective first (`находи́ть impf · найти́ pf`, partners
    from `aspect_partner`, a biaspectual verb shows `impf/pf`); for verbs, the я / ты / они
    present forms of the imperfective: the lemma's own, or, when the lemma is perfective, those
    of its imperfective partner looked up in the DB; then an empty answer slot between dashed
    lines and the example sentence (D29).
  - **Back:** a collapsed `<details>` "Etymology" at the top holding, for each entry, its stressed
    form and every meaning (with Wiktionary's qualifier, D28), then its origin: the parts it is
    built from, each with the first DB entry's meanings (a hyphenated part prefers a
    prefix/suffix/interfix entry; a part not in the DB is shown bare), or, if it has no parts,
    the ancestor chain (`← Old East Slavic знати ← Proto-Slavic *znati ← …`); then en/fr/de
    cognates. An origin identical to the previous entry's is shown once (знать verb/noun/adv).
    If no entry has parts, chain or cognates, "Etymology unknown" is shown after the meanings
    (meanings are always present). Below: the front again with the answer filled in, then the
    example's English translation, then the attribution line.
  - **Answer:** the first gloss of each entry, shortened, in entry order, joined by " / ",
    identical strings once. Shortening (changed 2026-12-23, after the first test deck): remove a
    leading bracketed qualifier ("(figuratively) "), cut at the first ":", " (" or ",", trim; if
    nothing is left, keep the original gloss; then remove a leading "to ". Examples: находить →
    "find", за́мок / замо́к → "castle / lock", знать → "know / nobility / it seems", отсрочить →
    "postpone". Before this change the whole first gloss was used, which gave answers such as
    "know: to be familiar with or accustomed to a person, place, or thing". The comma cut was
    added the same day, after synonym lists such as "postpone, to
    delay, to defer, to adjourn, to respite" still made answers long; it trades "nobility, noble
    people" for "nobility". The full glosses are still
    shown in the Etymology section, so cutting the answer loses nothing; it only removes words,
    never adds any.
  - **Fields:** `Lemma, PosBadge, AspectPair, PresentForms, Example, ExampleTranslation, Answer,
    Etymology`, each pre-rendered, escaped HTML. Data that needs further lookups (impf partner's
    forms, part glosses) is resolved in `build_notes`, so `render_fields` stays pure.
  - **Dropped from the card:** the source sentence and seen forms (D11), the etymology prose,
    and the separate POS, ancestor and PIE sections. `etymology_text` stays in the DB and still
    gates all structured etymology (D15); the `lookup` command still shows everything.
  - **Note type:** new model ID 1734598202, name "ankimaker Russian (v2)", because Anki cannot
    map existing notes onto a changed field list. Note GUIDs are unchanged. Cards from earlier
    test decks should be deleted before importing.
  - **Style:** from the reference card: centred rounded panel, grey badge, dashed rules, blue
    "Etymology" bar; light and night mode. No audio buttons until phase 4.
- **Why:** The learner asked for this layout, modelled on a card they already use. Showing the
  conjugation and an example on the front gives context without giving the meaning away; the
  meanings and word parts sit behind the collapsed section so they don't crowd the answer.
- **Alternatives (answer):** The whole first gloss (too long, e.g. знать). Cutting only at ":"
  and " (" (kept long synonym lists). A hand-written list of short answers (not Wiktionary
  data).
- **Alternatives (layout):** Keeping D25's field-per-section back (the learner's design replaces it). A
  `{{FrontSide}}` back (the answer sits between the front's dashed lines, so the back re-renders
  the face instead). Raw data fields with formatting in the template (Anki templates cannot loop
  over lists or look up other words). Keeping the old model ID (Anki would refuse or mangle the
  changed fields).

## D28. Loader stores present forms, etymology parts, the full chain, examples and every gloss
- **Date:** 2026-12-23
- **Decision:** The DB is rebuilt with:
  - **Every gloss** (no 5-gloss cap; supersedes that part of D2), and in `sense.raw_gloss` the
    same gloss with Wiktionary's qualifier from `raw_glosses` ("(figuratively) to think, to
    consider"), a trailing ":" trimmed, or the plain gloss when there is none.
  - **`present_forms`** (verbs): the first form whose tags are exactly {first-person, present,
    singular}, {second-person, present, singular} or {third-person, present, plural}.
    Perfective verbs have none (their forms are tagged `future`).
  - **`etymology_component`**: positional args of the first `af`/`affix`/`prefix`/`pre`/
    `suffix`/`suf`/`compound`/`com`/`confix`/`con`/`surf` template whose first arg is `ru`,
    inline modifiers (`<t:…>`) cut, empty/`-` args and `lang:term` args skipped, kept only if
    two or more parts remain. Old-style `prefix`/`suffix`/`confix` templates write the affix
    without its hyphen, so the hyphen is added on the side the template's name says. `surf` is
    included because some words give their parts only that way (найти: на- + -йти́). Templates
    from other languages (знак's Proto-Slavic `af`) are ignored.
  - **`etymology_chain`**: the `inh`/`inh+`/`der`/`bor`/`bor+` templates from `ru` in listed
    order, keeping the first term per language (drops repeated `inh+` lines and side notes such
    as идти's *šьdlъ), `-` terms skipped.
  - **`example`**: `senses[].examples` with `type` "example" (not quotations) and a translation
    (`translation` or `english`), verbatim, in sense order, from non-form-of senses.
  - As in D15, parts and chain are stored only for entries with `etymology_text`.
  - Full dump, 2026-12-23: 62,507 entries, 90,973 senses (29,400 with a qualifier);
    present forms for 6,286 of 6,694 impf and all 368 biaspectual verbs (18 pf verbs also
    carry present-tagged forms; they are not used, since a pf lemma takes its partner's);
    28,236 entries with parts (58,349 of 60,922 parts have their own DB entry); 13,093 with a
    chain; 18,597 examples on 9,096 entries. 22,516 entries have no parts, chain or cognate
    and show "Etymology unknown". The DB grew from 16.5 MB to 25.7 MB.
  - The fixture gains находить, найти, ходить and на- (23 lines, 19 usable entries; extends
    D14/D17).
- **Why:** D27 needs these, and each is read from a structured Wiktionary field, so nothing is
  inferred. The word-count limit for examples is applied when rendering (D29), so it can change
  without a rebuild.
- **Alternatives:** Generating present forms with pymorphy3 (no Wiktionary stress, breaks the
  stress rule). Parsing parts or the chain out of `etymology_text` (fragile; templates are
  structured). Reading the newer nested `ety` template (rare in this dump and the same entries
  also carry `inh` templates). Storing all conjugated forms (only three are shown).

## D29. Example sentences come only from Wiktionary until phase 3
- **Status:** Superseded by D33: Wiktionary examples are no longer used on cards. The 5–12 word
  limit is kept for AI sentences.
- **Date:** 2026-12-23
- **Decision:** A card's example is the first stored Wiktionary example (D28) of 5–12 words,
  in entry then sense order, where a word is a whitespace-separated token containing a letter
  (a dash is not a word). It is shown verbatim, stressed or not as Wiktionary has it, with its
  translation on the back. If no example qualifies, the field is blank. AI examples come in
  phase 3 (D21 stays Proposed for that part; its requirement that a Wiktionary example carry a
  stress mark is dropped, since the learner's spec does not ask for it).
- **Why:** Wiktionary data comes first and there is no LLM yet. 5–12 words keeps a sentence
  readable for a beginner yet long enough to give context.
- **Known cost:** Few cards get one: in the full DB 2,169 entries have a qualifying example
  (3,176 examples). In a test deck from a 147-word news text, 7 of 89 cards had one. Some
  qualifying examples are set phrases rather than sentences (ходи́ть по ни́точке, ходи́ть по
  стру́нке).
- **Alternatives:** Requiring stress marks (fewer examples still). Allowing quotations (long and
  literary). A looser length limit (more cards with an example, but harder sentences).

## D30. Claude Code may not read .env files
- **Date:** 2026-12-23
- **Decision:** `.claude/settings.json` (committed) denies the Read tool on `.env` and on the
  common `.env.*` variants (`.local`, `.*.local`, `.development`, `.production`, `.staging`,
  `.test`, `.backup`, `.bak`, `.old`, `.save`) at any depth. `.env.example` stays readable.
  Code reads secrets from the environment at runtime and never has them pasted in.
- **Why:** Secrets must never reach the assistant's context or logs. Claude Code deny rules
  always beat allow rules, so `.env.*` cannot be denied with `.env.example` allowed back;
  the variants are listed by name instead.
- **Known cost:** A `.env.<other>` file not on the list is not blocked; add it to the list if
  one is created. The rule covers Claude Code's file tools, not every shell command.
- **Alternatives:** Deny all of `.env.*` (also hides `.env.example`, which holds no secrets).
  Bracket patterns such as `.env.[!e]*` (tested; did not match reliably).

## D31. Phase 3 AI: Claude Haiku 5.5 with structured output, on by default
- **Date:** 2026-12-23
- **Decision:** `ankimaker deck` uses the Anthropic API with `claude-haiku-5-5` through the
  Python SDK's `messages.parse`, with a pydantic schema for each task (structured output), effort
  `low` and thinking left at its default. The key is read at run time from the environment, or
  from a `.env` file in the current directory via python-dotenv (a variable already set wins). It
  is never logged or printed. AI is on by default; `--no-ai` gives the phase-2 behaviour (top
  reading, no example). If a call is needed and there are no credentials, the command exits 1
  with a message naming `ANTHROPIC_API_KEY` and `--no-ai`; cached results need no key. A reply
  that does not end normally (`refusal`, `max_tokens`, `schema_enforcement_failed`), cannot be
  parsed, or hits an API error fails that call's batch; its items fall back.
- **Why:** The tasks are simple (choose an option, write a short sentence), so the smallest
  model is enough, and low effort keeps it cheap and fast. Structured output removes JSON parsing
  by hand. On by default because the learner wants AI sentences on every card (D33).
- **Alternatives:** A bigger model (more cost for little gain here). Tool use to force the
  shape (structured output is simpler). Off by default with `--ai` (the learner would have to
  remember the flag). Silently falling back when there is no key (hides a setup mistake).

## D32. Ambiguous words are resolved by the AI per occurrence
- **Status:** D58: if the AI fails or the call cap is reached there is no deck, so only `--no-ai` and an invalid answer fall back.
- **Date:** 2026-12-23
- **Decision:** Supersedes D24. Each distinct (word, sentence) occurrence of an ambiguous word is
  one item: the word, its sentence, and each distinct lemma option with its part of speech and
  its Wiktionary short answer (D27) as the meaning, or "(no dictionary entry)". The AI must reply
  with one of the listed lemmas; any other reply is rejected and not cached. After the choice the
  stopword filter and the name filter run again on the chosen lemma: a chosen stopword is dropped,
  and so is an option whose own highest-scoring parse is tagged Name/Surn/Patr
  (`LemmaOption.is_name`, the D22 rule applied to one option; `--keep-names` and
  `--keep-stopwords` still apply). The occurrence then merges into the note of its lemma, so the
  same word in two sentences can give two notes (стали → стать and сталь). A note with an
  AI-chosen occurrence is tagged `ai-resolved-ambiguity`; an occurrence that falls back (no AI,
  cap reached, invalid answer) takes the top reading as in D24 and its note is tagged
  `ambiguous`.
- **Why:** Context decides the reading, which is what D4 and D13 planned for. Per occurrence
  is correct when a word means different things in different sentences, and all occurrences
  still go in one batched call. The Wiktionary meanings let the model tell стать "become" from
  сталь "steel". Re-filtering is needed because the lemmas step only drops a word when all its
  options are stopwords or its top reading is a name.
- **Alternatives:** One choice per word from its first sentence (cheaper, wrong when meanings
  differ). Letting the AI also judge whether a word is a name (costs tokens for a cheap local
  check). Trying the next option when the chosen one has no Wiktionary entry (still D26: listed).

## D33. Every example sentence is AI-written
- **Status:** D58: a note still without a sentence is left out of the deck.
- **Date:** 2026-12-23
- **Decision:** Supersedes D29 and D21. At the learner's request every card's example sentence
  and its English translation are written by the AI; Wiktionary examples are not used on cards
  (they stay in the DB and in `ankimaker lookup`). Each item gives the lemma, its part of speech,
  the verb's aspect, the first gloss of the note's first entry (shortened as in D27) as the
  meaning to illustrate, and a form: "lemma" (dictionary form) or "inflected", fixed per lemma by
  the parity of the first byte of its SHA-256, which gives a stable mix of about half each and
  keeps cache keys stable. The prompt asks for one natural sentence of 5–12 words in basic
  vocabulary, no stress marks, and, for verbs, that exact verb and never its aspect partner
  (найти, not находить). A sentence is accepted only if it has 5–12 words (D29's count), some
  token lemmatizes (pymorphy3) to the note's own lemma, and the translation is not empty. Stress
  marks are stripped from it in any case. Rejected sentences are not cached; they are retried
  once in the same run, batched together, within the call cap. Notes still without a sentence
  are listed with the reason and get none. The card shows no "AI" label, since every sentence is
  AI; `ExampleSource` is set to "ai" for later use (D35).
- **Why:** The learner wants a sentence on every card: Wiktionary examples covered about 8%
  (7 of 89 cards in a test deck), and some were set phrases. Mixing sources would make the
  cards uneven. Stress comes only from Wiktionary, so AI sentences carry none. The lemma check
  catches the commonest mistake, using the aspect partner. Not caching a rejected sentence means
  a bad answer is never kept.
- **Known cost:** Every note costs one item. Sentences are not verified by a person. This is a
  deliberate exception to "Wiktionary first", recorded in CLAUDE.md; every other field still
  comes only from Wiktionary.
- **Alternatives:** AI only where Wiktionary has no example (the earlier plan; few Wiktionary
  sentences, uneven cards). Keeping an "AI, unverified" label (pointless when all are AI).
  Caching rejected sentences so a re-run never pays for them (a bad result would never be
  fixed). A random form per run (changes cache keys, so re-runs would pay again).

## D34. Cost controls: batching, a per-item cache, a call cap and a dry run
- **Status:** D55 adds a monthly limit and makes the call cap count every request, the library's retries included. D58: past the call cap there is no deck, instead of a fallback.
- **Date:** 2026-12-23
- **Decision:** Each task sends its items as one JSON list with short ids, up to 50 items per
  call, and matches results back by id. Results are cached per item in SQLite
  (`data/ai_cache.sqlite`, gitignored, `--ai-cache` to move it), keyed by the SHA-256 of the
  task, its prompt version, the model and the item, so a new text pays only for new words and a
  changed prompt (version bump) or model asks again. Only results that pass validation are
  stored; a failed call and items missing from a reply are not. Identical items in one run are
  sent once. `--max-api-calls N` (default 10) is a hard cap on calls per run, retries included;
  items past the cap fall back and are reported. `--dry-run` prints the model, the system
  prompts and the exact payload of each first-attempt call, the cache hits and the call count
  against the cap, then exits without calling the API or writing a deck or cache.
- **Why:** The learner asked for as few calls as possible, never paying twice and a hard cap.
  50 items keeps each reply well inside the output limit. Ten calls covers about 450 notes,
  more than a typical pasted text.
- **Alternatives:** The Message Batches API (half price, but asynchronous: the deck would wait
  minutes to hours). Caching whole batches (a new text would miss on every batch). No cap.

## D35. Note type v3: ExampleSource, WordAudio and SentenceAudio
- **Date:** 2026-12-23
- **Decision:** The fields `ExampleSource` ("ai" when the note has an example, else empty),
  `WordAudio` and `SentenceAudio` (empty until phase 4) are added after `Etymology`. None is
  shown on the card. Because the field list changes, the note type gets a new model ID,
  1734598203, and name "ankimaker Russian (v3)" (as in D27). Note GUIDs are unchanged. Cards
  from earlier test decks should be deleted before importing. Notes are tagged
  `ai-resolved-ambiguity` (D32) as well as `ambiguous`.
- **Why:** Adding the audio fields now means phase 4 does not change the note type again and
  force another delete and re-import. `ExampleSource` keeps the origin of the sentence on the
  note in case sources are mixed again later.
- **Alternatives:** Adding fields only when each phase needs them (one more note-type change).
  Leaving the source out (no record of where a sentence came from).

## D37. Word pronunciation comes from Wiktionary's IPA
- **Date:** 2026-12-23
- **Decision:** The loader stores each entry's `sounds[].ipa` verbatim, in listed order, in a new
  `pronunciation` table (`Entry.ipa`, shown by `ankimaker lookup`). An item with a tag or a note is
  skipped, because those mark regional, dated, proscribed or casual pronunciations (знать also
  lists a Belarusian one). A database without the table gives an error asking for `build-db`.
  Full dump, 2026-12-23: 59,909 of 62,507 entries have at least one (62,040 in all).
- **Why:** Speech needs the right stress (за́мок / замо́к), and stress is never guessed (data
  rules). Wiktionary's IPA states it, and also covers words not said as spelled (сего́дня with
  /v/, что with /ʂ/).
- **Alternatives:** Spelling-to-IPA rules over the stressed form (our own guesswork for irregular
  words). Storing the regional variants too (nothing uses them).

## D36. Audio comes from Azure Speech, with stress set by IPA phonemes
- **Date:** 2026-12-23
- **Status:** Partly confirmed by ear, see D41. Supersedes D9.
- **Decision:** Speech is made by Azure Speech (free F0 tier) through its REST API, using the standard
  library's `urllib`, as 24 kHz 48 kbit/s mono MP3. `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` are read
  at run time from the environment or `.env`; the key is never logged, and redirects are refused so
  it cannot reach another host. The default voice is `ru-RU-SvetlanaNeural`.
  - **Stress:** a word is sent as `<phoneme alphabet="ipa">`, using Wiktionary's IPA (D37) mapped to
    the phones Azure documents for ru-RU (ɐ→ʌ, e→ɛ, o/ɵ→ɔ, æ→a, ʊ/ʉ→u, ɫ→l; long consonants
    other than щ shortened; optional sounds in brackets dropped) with every syllable dotted. It is used only if every
    phone is in Azure's table and the syllable count and stress agree with the stressed spelling.
    Otherwise the plain word is sent and the voice chooses. This gives an IPA for 95% of single-word
    nouns, verbs, adjectives and adverbs in the full DB (48,854 of 51,380).
  - **`ankimaker audio-sample`** reads words and sentences three ways (plain, U+0301 mark, IPA) with one
    or more voices, by default Svetlana and Dmitry, so the learner can judge before any deck is made.
- **Why:** F0 is free and has Russian neural voices. Microsoft documents a ru-RU phone set but says
  nothing about stress marks in Russian text; one third-party project (github.com/gdainti/ru-stress-ipa)
  reports, by ear, that Azure ignores U+0301 and follows dotted IPA. An unknown phone makes Azure
  reject the request, hence the strict check.
- **Alternatives:** U+0301 in the text (reported ignored). A custom lexicon (must be hosted at a public URL).
  The Azure Speech SDK (a large native dependency for one HTTP call).

## D39. Audio cost controls: a file cache, a character cap and pacing
- **Status:** The wait after HTTP 429 is changed by D47 (at most 120 seconds). D50 and D55
  add a monthly limit, tracked locally.
- **Date:** 2026-12-23
- **Decision:** Each clip is stored in `data/audio/` (gitignored, `--audio-cache` to move it) under a name
  that is a hash of the voice, output format and SSML content, so nothing is generated twice and a
  changed voice or pronunciation gets a new file. Failed or empty replies are not stored.
  `--max-tts-chars` (default 50,000) is a hard cap per run on characters sent, counted as Azure bills
  them: everything inside `<voice>`, `<phoneme>` markup included. Retries count again. Requests are
  paced to F0's 20 per 60 seconds; HTTP 429 is retried twice, waiting as long as Azure asks. A used-up
  quota, a refusal or an unreachable service stops the run's requests. `--dry-run` shows what would be sent.
- **Why:** F0 allows 500,000 characters a month; the default cap is a tenth of that. The cap is per run:
  the tool does not track the monthly total.
- **Alternatives:** Counting only spoken letters (undercounts: a phoneme-tagged word is about 55
  characters). No pacing, relying on 429 retries (slower and wasteful). Tracking the month's total locally
  (would miss use from elsewhere; Azure's portal shows it).

## D38. What WordAudio and SentenceAudio contain
- **Status:** D57 changes what happens if some clips can't be made: no deck, unless the user allows it. The `[sound:…]` tags are superseded by D42 (used only with `--autoplay`). D60 changes where the buttons are: WordAudio no longer has the clip of a verb's other form. The rest stands.
- **Date:** 2026-12-23
- **Decision:**
  - **WordAudio:** `[sound:…]` tags for the spoken forms, in card order. For a verb: the first
    imperfective, then the first perfective form (as in the aspect line, whichever aspect the card is
    for); one tag if it is biaspectual or has no partner. Then every other headword form not said yet, so
    a homograph note says each (за́мок, замо́к). Each form is sent as IPA (D36) from the Wiktionary
    entry with that same stressed form. A word of several syllables without a usable IPA is sent plain and
    listed as "the voice chose the stress".
  - **SentenceAudio:** the example sentence as plain text; the voice chooses all of its stress.
  - Play buttons follow the lemma and the sentence, front and back, and are hidden when there is no audio.
  - Audio is on by default; `--no-audio` turns it off. With no key and uncached clips the command exits 1.
    If some clips cannot be made, the deck is still written and those notes are listed.
- **Why:** The learner asked for both aspects in one field. Example sentences carry no stress marks
  (data rules), and IPA inside a sentence has not been checked by ear.
- **Open:** a homograph in a sentence (замок) may be read with the wrong stress. Giving that word the IPA of the
  meaning the sentence was written for (D33) would fix it, once samples 07 and 08 are judged.
- **Alternatives:** Every aspect partner (some verbs have several; long autoplay). One file with both
  forms (cannot be replayed separately).

## D40. The note type keeps its ID when audio is added
- **Date:** 2026-12-23
- **Decision:** `MODEL_ID` 1734598203 and the name "(v3)" stay. Only the card HTML and CSS changed; the
  field list, field order and template name did not, and a test pins them.
- **Why:** Anki's importer compares note types by their fields and templates' identities, not by the template
  HTML. If those match, a newer import replaces the HTML and CSS, and updates notes with the same GUID
  without touching their cards. Checked with Anki 26.11's own importer, default options: a deck
  built by the `main` code, with four reviews done, then re-imported from this branch, gave 0 new notes, 11 of
  11 updated, one note type, and identical cards and review log, with no full sync forced.
  `tests/test_reimport.py` repeats this kind of check (`uv run --with anki pytest tests/test_reimport.py`; skipped
  without Anki's library, which is not a project dependency).
- **Known cost:** Only notes in the imported file are updated. An import option set to "Never" blocks it.
  Edits made to the card template in Anki are overwritten. A deck made without audio removes the
  sound from its notes, so the command warns.
- **Alternatives:** A new model ID (existing cards would have to be deleted, losing progress).

## D41. The voice is a setting; what has been checked by ear
- **Date:** 2026-12-23
- **Decision:** The deck voice is `--voice`, else `AZURE_SPEECH_VOICE` from the environment or `.env`, else
  `ru-RU-SvetlanaNeural`. The voice is part of the audio file name (D39) but not of the note's GUID, so a deck
  made with another voice updates the same notes with new files and keeps review progress (tested with Anki's
  importer, D40). The old voice's files stay in Anki until its Tools → Check Media is used.
- **Checked:** the project owner, who does not speak Russian, listened to the `ipa` samples of за́мок and
  замо́к in both voices. за́мок is clearly stressed on the first syllable; замо́к more on the second, with the
  first still fairly strong. So the IPA method is used for single words.
- **UNVERIFIED:** the samples of находи́ть, найти́, сего́дня and лёгкий, and all sentences. No Russian speaker has
  listened yet, and the learner has not chosen a voice.
- **Also seen:** no `mark` (U+0301) sample was byte-identical to its `plain` one (0 of 14), so the claim in D36
  that Azure ignores the mark is not confirmed. Marks are not used either way.
- **Alternatives:** A fixed voice (changing it would need a code edit). Naming files by word only (a new
  voice would clash with the old files in Anki).

## D42. Audio plays only when its button is clicked
- **Date:** 2026-12-23
- **Decision:** Each clip is a whole `<audio src="…" controls preload="none"></audio>` tag in the note's field.
  A script in the card template replaces each player with a small play button; if scripts do not run,
  the browser's own player stays. `deck --autoplay` writes `[sound:…]` tags instead, as before. The template is
  the same for both, and so are the clips, so switching sends nothing to Azure.
- **Why:** The learner must not have to change Anki's settings, and an `.apkg` cannot safely change them.
  Anki plays every `[sound:…]` tag by itself but ignores `<audio>`. Anki does count `<audio src>` as a media
  reference when the whole tag is in the field, so the file is imported and not listed as unused.
  A real `<button>` with class `tappable` is used because AnkiDroid's reviewer script leaves those alone
  when a tap would flip the card.
- **Checked:** With Anki 26.11's importer, the first real deck (71 notes, autoplay) with eight reviews done,
  re-imported in the new form: 0 new, 71 updated, cards and review log identical, sounds Anki would play by itself
  156 → 0, the same 154 media files, none unused or missing. `tests/test_reimport.py` repeats this on
  a small deck. The rendered card was clicked in Qt WebEngine (Anki desktop's engine), Chromium and WebKit:
  silent until clicked, one clip at a time.
- **Confirmed on Windows Anki desktop (2026-12-23):** the installed Anki 26.11 (Qt WebEngine 6.11.2) was run on a
  throwaway copy of the owner's collection. All 8 button clicks on two cards, front and back, played: `play()`
  succeeded and Windows received sound each time. A first report of "no sound" was the output device:
  Windows had switched to Bluetooth headphones when they reconnected, which the owner confirmed. No code changed.
- **UNVERIFIED:** AnkiDroid and AnkiMobile (iPhone) on real devices: whether the buttons play, and whether a tap
  on one also flips the card. The stress in example sentences (plain text, D38) has not been checked by a
  Russian speaker either, nor the words listed in D41.
- **Known cost:** Anki does not see these clips as audio, so its replay key (R), "Replay audio" and
  auto-advance's "wait for audio" do nothing for them.
- **Alternatives:** Turning autoplay off in the deck options (a setting, per person). `[sound:…]` with the
  template hiding it (still plays). Only the file name in the field and the tag in the template (Anki would list the file as unused). Anki's native player without a script (bulky).

## D43. The card script is tested in a browser, and CI runs every test
- **Date:** 2026-12-23
- **Decision:** `tests/test_card_browser.py` builds a deck with the real command, renders its card from the
  `.apkg` and clicks each play button in headless Chromium: silent until clicked, the right clip plays, one at
  a time. `anki` and `playwright` are in an optional dependency group (`uv run --group integration pytest`).
  GitHub Actions runs ruff, mypy and the whole suite on each pull request. When `CI` is set, `tests/conftest.py`
  turns every skip into a failure. The workflow uses no secrets, and tests still cannot reach Azure or Anthropic.
- **Why:** Deleting `player.play()` from the template passed all the tests, and the Anki import tests were
  skipped by default, so neither was protected.
- **Known cost:** The test fills in the template itself, not with Anki's renderer, and Chromium is not AnkiDroid's or
  AnkiMobile's web view: phones are still unverified (D42).
- **Alternatives:** Making both packages normal dev dependencies (large downloads for everyone). A list of tests
  that may not be skipped (a new one could be forgotten).

## D44. No deck is written when the voice is rejected or there is no audio at all
- **Status:** Tightened by D57. To be tightened by D51: a deck missing only some sound will need the user's agreement too.
- **Date:** 2026-12-23
- **Decision:** `deck` exits 1, writes nothing and leaves an existing file alone if Azure does not have the voice, or
  if not one clip is available (every request failed, or the character cap allowed none). Azure answers a bad
  voice and a bad phoneme alike with HTTP 400, so after the first 400 the client reads Azure's list of voices, once per
  run, and stops sending clips in a voice that is not on it. If only some clips fail, the deck is still written (D38);
  clips already cached count as available. `audio-sample` still writes the samples of its other voices.
- **Why:** A mistyped voice gave a silent deck and exit code 0, and importing it would remove the sound from
  cards already in Anki.
- **UNVERIFIED:** that Azure answers 400 for an unknown voice, and the list's content for a real key. If either differs,
  the "not one clip" rule still stops a new voice, since none of its clips are cached.
- **Alternatives:** Checking the list before every run (a request even when nothing is wrong). A fixed list of voices
  in the code (goes out of date). Writing no deck if any clip fails (one odd word would block a whole deck).

## D45. A reply cut short is a network error
- **Date:** 2026-12-23
- **Decision:** `http.client.HTTPException` (such as `IncompleteRead`) is handled like `OSError`: the run stops sending,
  keeps the clips already made and says Azure could not be reached.
- **Why:** It is not an `OSError`, so it ended the command with a traceback and no deck.
- **Alternatives:** Retrying at once (other network errors do not, and a second run continues from the cache).

## D46. Only MP3 audio is cached or reused
- **Date:** 2026-12-23
- **Decision:** A reply is stored only if it is MP3 from start to end: at least two layer III frames, each starting where
  the last one stops, with only an ID3 tag allowed around them. Cached files get the same check when read; one that
  fails counts as missing, so it is requested again and replaced. All 200 clips made so far pass.
- **Why:** Any non-empty reply (a login page, say) was cached for good and packed into decks.
- **Alternatives:** Checking only the first bytes or the Content-Type (misses a file cut short). Decoding with ffmpeg
  (a large dependency).

## D47. Waits for the rate limit are capped at two minutes and announced
- **Date:** 2026-12-23
- **Decision:** After HTTP 429 the wait is what Retry-After asks, at most 120 seconds, or 60 if it is not given. The
  command prints the wait before it starts. Two retries, as in D39, whose "waiting as long as Azure asks" this replaces.
- **Why:** F0's limit is per 60 seconds, so a longer wait does not mean pacing; a value of a day would have hung the
  command silently. After the retries it stops, and running again later continues from the cache.
- **Alternatives:** Stopping at once when asked to wait longer (gives up on a brief overload).

The decisions below were approved on 2026-12-25 for phase 5 (spec: `docs/phase5-spec.md`). Each says which
part builds it; until that part is merged, the behaviour is planned, not present.

## D48. The web app runs only on the owner's computer
- **Date:** 2026-12-25
- **Status:** Built in part 4; details in D59.
- **Decision:** Replaces the roadmap's Vercel Hobby hosting, password login and daily card limit. The app listens on
  127.0.0.1 only and has no password while that is so. A password is required before anyone else can reach it (part 5).
  It uses the local dictionary database. (Part 4.)
- **Why:** Nothing is exposed, so there is less to get wrong, and a full deck takes longer than a Vercel Hobby function
  may run (300 seconds). Monthly spending limits (D50) do the job the daily card limit was meant for.
- **Checked:** a server listening on 127.0.0.1 inside WSL opened from Windows at both `localhost` and `127.0.0.1`, and
  was refused at WSL's own network address (2026-12-25, WSL2 in NAT mode, using PowerShell, not a browser).
- **Alternatives:** Vercel from the start (above). Listening on the home network (anyone on it could spend the quota).

## D49. One page served by FastAPI, without Next.js
- **Date:** 2026-12-25
- **Status:** Built in part 4; details in D59.
- **Decision:** FastAPI serves one page of plain HTML, CSS and JavaScript, started by `ankimaker web`. (Part 4.)
- **Why:** One program to start, no build step, and all the work is in Python already.
- **Alternatives:** Next.js in front of FastAPI, as in the old roadmap (a second program and toolchain for one page).

## D50. Monthly limits: $1 for Anthropic, 400,000 characters for Azure
- **Date:** 2026-12-25
- **Decision:** On by default, counted per calendar month in one local record shared by the command line and the web app.
  The most a request could use is recorded before it is sent and corrected afterwards, so a crash or a failed call still
  counts. A request that could pass the limit is not sent. If the record can't be read, or the model's price isn't
  known, nothing is sent. The limits are changed in a settings file, never from the page. (Part 2.)
- **Why:** The owner wants no possible bill. 400,000 leaves a margin under F0's 500,000 free characters.
- **Known cost:** Deleting the record resets the count, and other uses of the same keys are not seen. The provider's own
  settings (prepaid credit without auto-reload, the F0 tier) are the backstop; the README will remind the owner.
- **Found while planning:** the Anthropic library retries a failed call twice by default, and D34's call cap doesn't count
  those retries. Part 2 fixes this.
- **Alternatives:** Only the per-run caps (many runs add up). Asking the providers for usage (needs admin keys, and lags).

## D51. No deck with missing sound without the user's agreement
- **Status:** Built in D57 for the command line.
- **Date:** 2026-12-25
- **Decision:** Tightens D38 and D44. If any clip can't be made, no deck is written until the user agrees, for that deck,
  to go without the missing sound. The app checks that the voice service answers before it spends anything on AI.
  (Part 3; the page's version is in part 4.)
- **Why:** Azure stops around 2027-01-22. With some clips cached, a deck would otherwise be partly silent, and
  importing it would remove sound from cards already in Anki.
- **Alternatives:** Writing the deck with a warning, as now (easily missed, above all on a phone).

## D52. The voice service is replaceable; the new voice is chosen later
- **Status:** The voice layer is built in D57; the new voice is still to be chosen.
- **Date:** 2026-12-25
- **Decision:** Deck making asks a voice service for a word (with Wiktionary's IPA and stressed spelling) or a sentence, and
  each service turns that into its own request. It also states its voices, limits and pacing. Clips made with Azure keep
  their file names, so none is made again. Azure won't be upgraded. Silero v5 is tried first, then Piper, by 2027-01-15
  (issue #8). (Part 3.)
- **Why:** Requests are Azure's own markup today, so another service couldn't be used without changing deck making.
- **Alternatives:** Upgrading Azure (the owner declined). Google (charges automatically past its free allowance).

## D53. Closing the page doesn't stop a deck; cancelling keeps what was made
- **Date:** 2026-12-25
- **Status:** Built in part 4; details in D59.
- **Decision:** One deck is made at a time, by the server, not the page. Opening the page again shows its progress or
  result. Cancelling stops before the next request; finished clips and sentences stay cached, and everything sent stays
  counted. (Part 4.)
- **Why:** A deck takes about ten minutes, and phones close pages in the background.
- **Alternatives:** Tying the work to the open page (a locked phone would lose it).

## D54. The app is designed for the learner, not only the owner
- **Date:** 2026-12-25
- **Status:** Built in part 4; details in D59.
- **Decision:** The learner will later use it on their own phone or laptop. From the start the page must work on a phone,
  use plain words in every message, and never receive an API key. How the learner gets in is decided in part 5; the spec
  recommends a private Tailscale connection plus a password.
- **Why:** Fitting these in later would mean redoing the page.
- **Alternatives:** Building for the owner first and reworking it.

## D55. How the monthly limits are enforced
- **Status:** D56 adds fixed maximums, a higher Anthropic price and a check on the clock.
- **Date:** 2026-12-25
- **Decision:** Builds D50 (part 2 of phase 5).
  - **Where:** in the Anthropic and Azure clients themselves, right before each request, so no command or page can go
    around it.
  - **What is counted:** Azure: the characters inside `<voice>`. Anthropic: first the most the call could cost (one token per
    byte of prompt, 2,000 more for what the API adds, and the full 16,000 output tokens; about one US cent), then
    corrected to the tokens the reply reports. A failed, cut-off or interrupted call keeps the full amount.
  - **Retries:** the Anthropic library's own are turned off (`max_retries=0`). Ours replace them: up to two more tries for a
    passing problem (busy, rate limited, connection lost), each counted against `--max-api-calls` and the month.
  - **At a limit:** the command stops, exits 1 and writes no deck. This differs from the per-run caps, which still give a
    partial deck.
  - **Two runs at once:** the total is read and added to under one SQLite write lock.
  - **In doubt, nothing is sent:** a damaged, empty, unreadable or read-only record; a mistake or an unknown name in the
    settings; a model with no known price (`ai/pricing.py`).
  - **Files:** `~/.local/state/ankimaker/usage.sqlite` and `~/.config/ankimaker/settings.toml`. In the home folder, not
    `data/`: `.env` is found from any subfolder, so a record tied to the folder would have started again from zero there.
  - Months are calendar months in UTC.
- **Why:** The owner wants no possible bill, so every doubt is settled by counting more or sending less.
- **Known cost:** Failed calls that were free still use up the allowance, about one US cent each for Anthropic. Usage before this
  was built isn't counted. A deleted record can't be noticed. When a provider's own month starts is not confirmed.
- **Alternatives:** Checking in the commands (easy to forget in the web app). A JSON file with a lock file (a crash can leave
  either half done). Refunding calls that failed with an error status (it isn't certain they are free).

## D56. Tighter monthly limits after the review of PR #10
- **Date:** 2026-12-25
- **Decision:** Adds to D55.
  - **Fixed maximums** in the code: $5 a month for Anthropic and 450,000 characters for Azure. A higher setting stops the
    command with an error that names the file and the maximum. It is never lowered quietly.
  - **The settings file is always shown:** `deck` and `audio-sample` start with the limits and the file they come from, or say
    that none was found and where it was looked for. `deck --no-ai --no-audio` can't send anything, so it doesn't.
  - **Every Anthropic call is counted at 1.1 times the price,** the price of processing kept in the US.
  - **A later month in the record** than the clock's stops everything: the clock is wrong now, or was when the entry was
    made. The month is read after waiting for the lock, so a wait over the turn of the month doesn't look like that.
- **Why:** An extra zero in the settings was accepted as it stood, and a file saved under the wrong name was ignored without a
  word. A workspace can be set to US-only processing, which the app can't see before a call. A clock set back gave a month
  that was already used up, or an earlier one, a new allowance.
- **Known cost:** Without a US-only workspace, the Anthropic limit is reached about 9% early. If the clock was once in the
  future, the record has to be deleted by hand, after checking the real usage.
- **Alternatives:** Lowering a too-high setting to the maximum (hides the mistake). Setting `inference_geo` to `global` (the
  owner's choice is not to; a workspace that only allows the US would refuse it). Reading the region from the reply (not
  known before the call, or when it fails).

## D57. The voice layer, and no deck with missing sound
- **Status:** D58 closes the gap about cards with no sentence, and stops before the AI if the words alone can't fit.
- **Date:** 2026-12-25
- **Decision:** Builds D51 and D52 (part 3 of phase 5).
  - **A voice service** is a subclass of `VoiceService` (`audio/voice.py`). It turns a word (stressed spelling and IPA) or a
    sentence into its own request, and states its name, pacing and whether it costs money. Azure is the first one.
  - **Limits:** the base class counts every request before sending it, so a service only declares which monthly limit it
    counts towards. There is no default: a service that doesn't say can't be used.
  - **Clip names:** Azure's are exactly as before. Any other service's name is part of its clips' file names, and a clip
    given to the wrong service is an error.
  - **Missing sound:** if any clip can't be made, for whatever reason, `deck` exits 1 and leaves an existing file alone.
    `--allow-missing-sound` is the user's agreement for that run; its help text, the error that offers it and the result all
    say that importing removes existing sound. A voice that doesn't exist is an error even then.
  - **Check before the AI:** made just before the first AI request, so a fully cached run sends nothing. Azure's check reads its
    free list of voices. It also stops if this month's limit is used up.
- **Why:** Azure stops around 2027-01-22, and a partly silent deck would remove sound from cards already in Anki.
- **Known gaps:** Azure's check can't see how much of Azure's own quota is left. A card with no example sentence, because the AI
  gave no valid one, has no sentence to say and doesn't count as missing sound.
- **UNVERIFIED:** the check against the real Azure.
- **Not changed:** `audio-sample` compares three kinds of Azure request, so it is still only for Azure.
- **Alternatives:** Checking at the start of every run (sends a request when nothing is needed). Making one real clip as the
  check (costs characters). Leaving each service to count its own requests (easy to forget).

## D58. No deck with missing sentences, and saving can't damage a deck
- **Date:** 2026-12-25
- **Decision:** After the review of PR #12. Changes D32, D33, D34 and D57.
  - **The AI fails, or a limit or the call cap stops it:** `deck` exits 1 and leaves an existing file alone, whether it was
    choosing readings or writing sentences. Finished results stay cached, so running it again continues. A reply that can't
    be used at all (refused, cut off, malformed) counts as a failure, after the retry sentences get.
  - **The AI answers, but gives no valid sentence for a word, twice:** the word is left out of the deck and listed as the last
    line, so importing can't change its card. If no word is left, there is no deck. An invalid *reading* still takes the
    likeliest one (D32): that card is complete.
  - **`--no-ai`** still works, and warns that importing removes existing sentences and their sound.
  - **Room for the words:** before each step that pays the AI, the word clips not made yet must fit within
    `--max-tts-chars` and what is left of the month. Not with `--allow-missing-sound`.
  - **Folders:** before anything is sent, the folders for the deck, the sound and the sentences are tried with a temporary
    file. Folders are not created by the check, and a deck folder that doesn't exist is an error, as it may be mistyped.
    `audio-sample` checks its two folders as well.
  - **Saving:** the deck is written under a temporary name in the same folder, then swapped in with one rename.
- **Why:** An import replaces every field. With the AI down, a deck was written with no sentences at all, and importing it
  removed them, and their sound, from cards already in Anki. genanki writes straight over the old file, so a full disk or
  Ctrl-C destroyed it.
- **Known gaps:** Words whose reading the AI still has to choose are counted only once it has chosen, so that step can be paid for
  before the words turn out not to fit. The sentences' own sound can't be counted before they are written. The usage
  record's folder isn't in the check: if it can't be written to, `reserve` already stops everything (D55).
- **Alternatives:** Writing the card without its sentence and warning (the import still removes the old one). Leaving out only the
  words an outage affected (a partial deck, easily taken for a complete one). An `--allow-missing-sentences` option (nobody
  needs it; `--no-ai` exists).

## D59. How the page works
- **Date:** 2026-12-25
- **Decision:** Part 4 of phase 5. Carries out D48, D49, D51, D53 and D54.
  - **Start:** `ankimaker web`, at `http://localhost:8765` (`--port` changes it). There is no option for the address: it is
    always 127.0.0.1. In WSL it opens the Windows browser, after waiting until Windows can reach the address, which took up
    to 0.7 seconds. A second copy doesn't start.
  - **Shared code:** the deck-making steps moved from `cli.py` to `making.py`, used by both. The page adds only a watcher
    that sees the progress and can stop it before the next request.
  - **Other websites:** every request must name this address (`Host`). Anything under `/api/` must also not come from another site
    (`Sec-Fetch-Site`, `Origin`), and anything that acts must carry the page's own `Origin` and be JSON. The page can't be
    shown in a frame, or load anything from elsewhere.
  - **Check:** `planning.py` reads the caches and sends, records and writes nothing. It works out the most the deck could use,
    counting every possible reading, retries, and 120 characters for each sentence not written yet. Those numbers become the
    deck's own caps, shared by every try from the same Check. The time is a guess from the rate limit and 15 seconds per AI call.
  - **Text limit:** 3,000 characters, about two pages. Longer text is refused, never cut.
  - **Sound at the top of the page:** opening the page asks Azure for its list of voices, which is free, at most every five minutes.
  - **What is kept:** the last deck, its text and its state, in `~/.local/state/ankimaker/web`. An older deck is deleted when a
    new one is finished. If the app stops halfway, the page says so next time; it doesn't carry on by itself.
  - **Messages:** a fixed list in `web/messages.py`. The technical reason goes to the terminal, with keys taken out.
  - **Missing sound:** offered only after sound failed or can't fit, with a warning, a tick box and a second button. The
    server accepts only a real `true`.
  - **New packages:** `fastapi` and `uvicorn`.
- **Why:** A browser will send requests to this computer for any website that asks, so listening on 127.0.0.1 alone doesn't stop
  another site spending the month's allowance. Percentages are shown instead of dollars and characters, as the learner has no
  use for either.
- **Known gaps:** Any program on this computer can use the page; only a password would stop that (part 5). Clearing one deck in one
  tab clears it in the others. The downloaded file can't be fetched again after "Make another deck".
- **Alternatives:** A secret in the page's address (it would have to be typed or bookmarked, and the checks above already stop other
  sites). Starting an unfinished deck again by itself (it could spend without anyone asking). WebSockets for the progress
  (asking once a second is simpler, and recovers by itself).

## D60. Each play button is beside the word it plays
- **Date:** 2026-12-25
- **Decision:** Changes D38. The learner's request.
  - **Headword:** its one button plays the headword. The clip is in WordAudio, as before.
  - **A verb's other form:** its button is beside it on the aspect line, so its clip is in AspectPair. The headword is
    repeated on that line without a button. If several partners are listed, only the first has a clip (D38).
  - **Two headwords (за́мок / замо́к):** each has its button right after it. WordAudio repeats the words with their buttons, and the
    template's script removes the plain copy, so the Lemma field stays plain text.
  - Cards for words with one form are unchanged, and so are the clips made, their names, the fields and the note type's ID.
- **Why:** Both buttons were after the headword, imperfective first, so on a perfective verb's card the first one played the
  other verb.
- **Checked:** The first real deck (71 notes), built from copies of the caches by the old and new code with sending
  blocked, imported one after the other with Anki's own importer: nothing sent, 0 new, 71 updated, cards and review log identical, the
  same 154 media files, none unused or missing. 14 notes changed: 13 verbs and one with two headwords.
- **Known cost:** Cards in Anki change only when their deck is made again and imported. Until then they keep both buttons after the headword.
- **Alternatives:** A new field for the other form's clip (Anki would not update existing notes, D40). Moving the buttons with
  a script only (cards already in Anki don't say which clip is which word). Buttons inside the Lemma field (file names would
  show in Anki's browser and break searching for the word).
