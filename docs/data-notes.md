# Data notes: what the Wiktionary extract contains

Measured on 2026-12-19 by building the full database from
`kaikki.org-dictionary-Russian.jsonl` (948 MB, 443,260 lines) with the code at commit
`87d031c`. The build takes about 16 seconds. Rerun it after any parsing change and update
the numbers here.

## Coverage

| Measure | Entries |
|---|---|
| Usable entries (Russian, not form-of only) | 62,507 |
| With `etymology_text` | 43,727 |
| With a PIE form (any) | 1,257 |
| PIE form from a `root` template | 839 |
| PIE form from the `inh`/`der` chain | 678 |
| With an oldest ancestor | 13,093 |
| Oldest ancestor is Proto-Indo-European | 669 |
| With an en/fr/de cognate (any) | 509 |
| English cognate | 329 |
| German cognate | 176 |
| French cognate | 77 |
| Verbs | 13,210 |
| Verbs with an aspect partner | 10,782 |
| Imperfective / perfective / biaspectual verbs | 6,694 / 6,010 / 368 |
| Verbs with no aspect found | 138 |
| Lookup keys shared by more than one entry (homographs and POS splits) | 2,947 |

The rows behind these: 89,714 glosses, 11,908 aspect partners, 609 cognates. The PIE rows
overlap (an entry can have both a root and a chain form), so 839 + 678 is more than 1,257.
The most common oldest ancestors are Proto-Slavic (3,714), English (1,523), French (1,364),
German (880), Latin (687) and Proto-Indo-European (669).

Only about 2% of entries have a PIE form and 1% a cognate. A card will usually show no
structured etymology, and that is correct: nothing is invented to fill the gap.

## Extraction rules (summary)

Full reasoning is in `docs/decisions.md` (D15 to D18).

- **Etymology text:** Wiktionary's `etymology_text`, with only the "Etymology tree" page
  diagram removed (D18). Structured etymology is stored only for entries that have text.
- **Cognates:** `cog` templates whose language code is exactly `en`, `fr` or `de`.
  Old and Middle English or German, and `noncog`, are excluded.
- **PIE forms:** a `root` template with source `ine-pro` (kind `root`), and the `ine-pro`
  term of an `inh`/`inh+`/`der`/`bor`/`bor+` template from `ru` (kind `chain`). Both are kept.
- **Oldest ancestor:** the oldest stage among those chain templates (PIE, Balto-Slavic,
  Proto-Slavic, Old East Slavic, then any other language), first listed on a tie. The
  language is stored as Wiktionary's code.
- **Stress:** the `canonical` form, else the current infinitive, else the plain word. Never
  guessed.
- **Aspect:** from that form's tags, else the `impf`/`pf` text in `head_templates`.
- **Aspect partners:** forms tagged only `perfective` or `imperfective` (plus `suppletive` or
  `semelfactive`) that are not the headword.
- **Glosses:** up to 5 per entry, skipping form-of senses, keeping the last (specific) item of
  each sense's `glosses`.
- **Skipped entries:** other languages, and entries whose senses are all form-of (such as
  стали).

## Real-data surprises

- `etymology_number` is a string (`"1"`), not an integer.
- Some verbs have no `canonical` form (стать). Wiktionary's stress is still available on the
  infinitive form (`ста́ть`).
- The `root` template is not the only place PIE appears. The chain also names it (знать has the
  root `*ǵneh₃-` and the chain form `*ǵnéh₃t`), so both are read.
- A `root` template can name several roots in positional args 3, 4, and so on (маять).
- The last template in the chain is not always the oldest: идти ends with a side note
  (`*šьdlъ`) after its main chain, so age is ranked, not taken from position.
- 196 `etymology_text` values contain the page diagram "Etymology tree" (a line of tree rows
  such as `Polish zamekbor.` and `▲`). 192 are stripped. Four are left as they are because
  there is no clean boundary: Азербайджан, and смотреть, католик and Кюрасао where the prose
  is glued onto the diagram's last line. They can be fixed by hand if they matter.
- Two entries begin with a "PIE word" box before the diagram. It is also page UI, but it is
  outside the diagram, so it is left in.
- One entry in the dump had cognate templates but no `etymology_text`. Its structured
  etymology is dropped, so the data rule "etymology comes only from `etymology_text`" holds.
- Entries that share an etymology share its cognates: the three знать entries (verb, noun,
  adverb) each carry en `know` and de `kennen`.
- Homographs (за́мок / замо́к) are separate entries with their own etymology, and a third
  замок entry (a verb form) is form-of only and is skipped.

## Stress marks on monosyllables (expected behaviour)

Wiktionary does not mark stress on one-syllable words, so the noun and adverb знать are stored
as `знать`, while the verb is `зна́ть` (the verb has a marked infinitive form). This is correct:
stress is never guessed (CLAUDE.md data rules), and a one-vowel word has only one place for it.
Of 3,082 single-word entries with exactly one vowel, 2,716 have no mark. Missing marks are not
only a monosyllable matter, though: 930 entries with two or more vowels also have none (for
example козел, белый, вертолет), so a card must cope with an unmarked word of any length.

## Open finding: cognates named in the text but not in a `cog` template

Checked 2026-12-19. The знать text says "English know, kenning, canny", but only `know` is
extracted. Cause: the entry's `etymology_templates` hold a single English `cog` template
(`know`). `kenning` and `canny` appear only in `etymology_text` and in `etymology_links` (as
`kenning#English` and `canny#English`), with no template of their own. The loader reads only
`cog` templates (D15), so it never sees them. This is not a bug in the template reading: the
data simply lacks the structure.

Scale, over the 331 entries with text and an English `cog` template: 56 also link to at least
one English term that has no `cog` template (знать x3, спать: hypnosis and somnolent, стена:
stain). Not fixed yet. Options for later: read English terms from `etymology_links` (but a
link can also be a non-cognate English gloss, so it needs a check against the text's
"Cognates include" sentence), or leave it, since the text itself still reaches the card whole.

## Usage examples (`senses[].examples`)

Counted 2026-12-19 over the raw dump with a simple filter: Russian entries whose senses are
not all `form_of`/`alt_of` (59,659 entries; the loader's count is 62,507, so its rule is a
little different). The loader does not store examples yet.

| Kind (`type`) | Examples | Entries | With stress mark | With English translation | With both |
|---|---|---|---|---|---|
| All | 28,315 | 15,267 | 26,345 (14,241) | 25,763 (14,337) | 24,038 (13,396) |
| `example` (short usage example) | 19,119 | 9,208 | 18,366 (8,889) | 18,619 (9,086) | 17,915 (8,772) |
| `quotation` (with a source `ref`) | 7,773 | 6,880 | 6,660 (5,990) | 7,115 (6,318) | 6,114 (5,507) |
| No `type` | 1,423 | 473 | 1,319 (414) | 29 (22) | 9 (7) |

Brackets show entries. So about a quarter of usable entries (15,267 of 59,659) have any
example, and about 9,200 have a short `example`. Stress is a combining acute accent (U+0301) in
`text`; the translation is `english` or `translation`. Quotations carry `ref` (7,764 of 7,773),
`example` items almost never do (4). The untyped items are mostly text-only (collocations and
the like): nearly all are stressed but only 29 have a translation. Examples are Wiktionary
data, so they take priority over the LLM sentences of phase 2 (CLAUDE.md data rules).

## Known issues in lemma extraction (not fixed)

Found 2026-12-19 by running `ankimaker lemmas` on a sample sentence. They are recorded here
and left alone for now.

1. **Abbreviations become candidates, and the name filter has false positives.** People's
   names (Трамп, Тодд, Эпштейн) are now dropped by default (D22), but abbreviations such as
   США and ФБР are kept as lemmas (`сша`, `фбр`), and Wiktionary may have no entry for them.
   The name filter also drops some ordinary words whose top pymorphy3 reading is a name:
   1,227 of 49,532 common Wiktionary words (кит, лев, мороз, лава, джем, бор). `--keep-names`
   turns it off.
2. **Stopwords with a rare alternative reading slip through.** The filter drops a word only if
   all its lemma options are stopwords (D6), so a rare extra reading keeps it in: для
   (also длить, a gerund, score 0.00), может (also a conjunction reading, 0.05), уже (also уж
   and узкий) and вероятно (adverb, adjective, conjunction). They show up as ambiguous
   candidates. They could be re-filtered after phase 2's LLM resolves the ambiguity (D4), when
   the intended lemma is known and can be checked against the stopword list.
3. **Fixed phrases are split.** Each word is handled alone, so вряд ли and несмотря на are not
   found as phrases. вряд and несмотря come out as separate candidates (ли and на are dropped
   as stopwords), and neither word is meaningful alone.
