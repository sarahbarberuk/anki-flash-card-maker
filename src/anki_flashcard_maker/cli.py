"""The `ankimaker` command line: lemmas, build-db, lookup and deck."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from anki_flashcard_maker.apkg import write_apkg
from anki_flashcard_maker.notes import build_notes, choose_example, lang_name
from anki_flashcard_maker.pipeline import LemmaEntry, extract_lemmas
from anki_flashcard_maker.wiktionary.load import build_db
from anki_flashcard_maker.wiktionary.lookup import DEFAULT_DB_PATH, WiktionaryDB
from anki_flashcard_maker.wiktionary.models import Entry


def _format_lemma(entry: LemmaEntry, *, context: bool = False) -> str:
    if entry.ambiguous:
        options = " / ".join(f"{o.lemma} ({o.pos or '?'}, {o.score:.2f})" for o in entry.options)
        head = f"{entry.key}  AMBIGUOUS: {options}"
    else:
        head = entry.options[0].lemma
    lines = [f"{head}  x{entry.count}  forms: {', '.join(entry.surface_forms)}"]
    if context:
        lines.append(f"    {entry.occurrences[0].sentence}")
    return "\n".join(lines)


def _format_entry(entry: Entry) -> str:
    title = f"{entry.stressed} ({entry.pos}"
    if entry.aspect:
        title += f", {entry.aspect}"
    title += ")"
    lines = [title]
    lines.extend(f"  - {gloss}" for gloss in entry.raw_glosses or entry.glosses)
    if entry.aspect_partners:
        partners = ", ".join(f"{p.partner} ({p.relation})" for p in entry.aspect_partners)
        lines.append(f"  aspect partners: {partners}")
    if p := entry.present_forms:
        lines.append(
            f"  present: я {p.first_sg or '-'}, ты {p.second_sg or '-'}, они {p.third_pl or '-'}"
        )
    if entry.etymology_text:
        lines.append(f"  etymology: {entry.etymology_text}")
    if entry.components:
        lines.append("  parts: " + " + ".join(entry.components))
    if entry.chain:
        lines.append("  chain: " + " ← ".join(f"{lang_name(c.lang)} {c.term}" for c in entry.chain))
    if entry.ancestor:
        lines.append(f"  oldest ancestor: {entry.ancestor.term} [{entry.ancestor.lang}]")
    if entry.pie_forms:
        lines.append("  PIE: " + ", ".join(f"{p.form} ({p.kind})" for p in entry.pie_forms))
    for c in entry.cognates:
        extra = f" '{c.gloss}'" if c.gloss else ""
        lines.append(f"  cognate [{c.lang}]: {c.term}{extra}")
    for x in entry.examples:
        lines.append(f"  example: {x.text} — {x.translation}")
    return "\n".join(lines)


def _cmd_lemmas(args: argparse.Namespace) -> int:
    text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    entries = extract_lemmas(text, keep_stopwords=args.keep_stopwords, keep_names=args.keep_names)
    for entry in entries:
        print(_format_lemma(entry, context=args.context))
    return 0


def _cmd_build_db(args: argparse.Namespace) -> int:
    jsonl = Path(args.jsonl)
    if not jsonl.is_file():
        print(f"error: dump not found: {jsonl}", file=sys.stderr)
        return 1
    count = build_db(jsonl, Path(args.out))
    print(f"Built {args.out} with {count} entries")
    return 0


def _cmd_lookup(args: argparse.Namespace) -> int:
    try:
        with WiktionaryDB(Path(args.db)) as db:
            entries = db.lookup(args.word)
    except FileNotFoundError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if not entries:
        print(f"No Wiktionary entry for {args.word}", file=sys.stderr)
        return 1
    print("\n\n".join(_format_entry(e) for e in entries))
    return 0


def _cmd_deck(args: argparse.Namespace) -> int:
    text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    lemmas = extract_lemmas(text, keep_stopwords=args.keep_stopwords, keep_names=args.keep_names)
    try:
        with WiktionaryDB(Path(args.db)) as db:
            notes, skipped = build_notes(lemmas, db)
    except FileNotFoundError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if skipped:
        print(
            f"Skipped {len(skipped)} words with no Wiktionary entry: {', '.join(skipped)}",
            file=sys.stderr,
        )
    if not notes:
        print("error: no notes to write", file=sys.stderr)
        return 1
    count = write_apkg(notes, Path(args.out), args.deck_name)
    ambiguous = sum(n.ambiguous for n in notes)
    examples = sum(choose_example(n.entries) is not None for n in notes)
    print(
        f"Wrote {count} notes to {args.out} "
        f"({ambiguous} tagged ambiguous, {examples} with an example sentence)"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ankimaker", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("lemmas", help="list lemma candidates for Russian text (stdin or FILE)")
    p.add_argument("file", nargs="?", help="text file; reads stdin if omitted")
    p.add_argument("--keep-stopwords", action="store_true", help="do not filter stopwords")
    p.add_argument("--keep-names", action="store_true", help="do not filter people's names")
    p.add_argument("--context", action="store_true", help="show the first sentence of each lemma")
    p.set_defaults(func=_cmd_lemmas)

    p = sub.add_parser("build-db", help="build the Wiktionary SQLite database from a kaikki dump")
    p.add_argument("jsonl", help="kaikki.org Russian JSONL dump")
    p.add_argument("--out", default=str(DEFAULT_DB_PATH), help="output database path")
    p.set_defaults(func=_cmd_build_db)

    p = sub.add_parser("lookup", help="show Wiktionary entries for a lemma")
    p.add_argument("word")
    p.add_argument("--db", default=str(DEFAULT_DB_PATH), help="database path")
    p.set_defaults(func=_cmd_lookup)

    p = sub.add_parser("deck", help="write an Anki .apkg for Russian text (stdin or FILE)")
    p.add_argument("file", nargs="?", help="text file; reads stdin if omitted")
    p.add_argument("-o", "--out", default="ankimaker.apkg", help="output .apkg path")
    p.add_argument("--deck-name", default="Russian", help="Anki deck name")
    p.add_argument("--db", default=str(DEFAULT_DB_PATH), help="database path")
    p.add_argument("--keep-stopwords", action="store_true", help="do not filter stopwords")
    p.add_argument("--keep-names", action="store_true", help="do not filter people's names")
    p.set_defaults(func=_cmd_deck)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.func(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
