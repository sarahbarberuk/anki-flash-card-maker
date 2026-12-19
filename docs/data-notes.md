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
