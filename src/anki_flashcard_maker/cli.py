"""The `ankimaker` command line: lemmas, build-db, lookup and deck."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from anki_flashcard_maker.ai.batch import CallBudget
from anki_flashcard_maker.ai.cache import DEFAULT_CACHE_PATH, AICache
from anki_flashcard_maker.ai.client import AIBackend, AICredentialsError, AnthropicBackend
from anki_flashcard_maker.ai.deck import AIReport, FilterFlags, dry_run_text, make_notes_with_ai
from anki_flashcard_maker.apkg import write_apkg
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import NoteData, build_notes, lang_name
from anki_flashcard_maker.pipeline import LemmaEntry, extract_lemmas
from anki_flashcard_maker.resolution import resolve_occurrences
from anki_flashcard_maker.wiktionary.load import build_db
from anki_flashcard_maker.wiktionary.lookup import (
    DEFAULT_DB_PATH,
    OutdatedDatabaseError,
    WiktionaryDB,
)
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
    if entry.ipa:
        lines.append(f"  IPA: {', '.join(entry.ipa)}")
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
    except (FileNotFoundError, OutdatedDatabaseError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if not entries:
        print(f"No Wiktionary entry for {args.word}", file=sys.stderr)
        return 1
    print("\n\n".join(_format_entry(e) for e in entries))
    return 0


DEFAULT_MAX_API_CALLS = 10


def _report_ai(report: AIReport, budget: CallBudget) -> None:
    print(
        f"AI: {report.calls} call(s) of {budget.max_calls} allowed, {report.hits} cache hit(s); "
        f"{report.resolved_by_ai} of {report.resolve_items} ambiguous occurrence(s) resolved; "
        f"{report.examples_added} example sentence(s)"
    )
    if report.resolve_failed:
        print(
            f"{report.resolve_failed} ambiguous occurrence(s) got an invalid answer "
            "and use the top reading (tagged ambiguous)",
            file=sys.stderr,
        )
    if report.resolve_capped:
        print(
            f"--max-api-calls reached: {report.resolve_capped} ambiguous occurrence(s) "
            "use the top reading (tagged ambiguous)",
            file=sys.stderr,
        )
    if report.examples_rejected:
        listed = ", ".join(f"{lemma} ({reason})" for lemma, reason in report.examples_rejected)
        print(
            f"No example for {len(report.examples_rejected)} word(s): {listed}",
            file=sys.stderr,
        )
    if report.examples_capped:
        print(
            f"--max-api-calls reached: no example for {len(report.examples_capped)} word(s): "
            + ", ".join(report.examples_capped),
            file=sys.stderr,
        )


def _cmd_deck(args: argparse.Namespace, ai_backend: AIBackend | None) -> int:
    text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    lemmatizer = Lemmatizer()
    lemmas = extract_lemmas(
        text, lemmatizer, keep_stopwords=args.keep_stopwords, keep_names=args.keep_names
    )
    flags = FilterFlags(keep_stopwords=args.keep_stopwords, keep_names=args.keep_names)
    backend = ai_backend or AnthropicBackend()
    budget = CallBudget(args.max_api_calls)
    report: AIReport | None = None
    notes: list[NoteData]
    try:
        with WiktionaryDB(Path(args.db)) as db:
            if args.no_ai:
                notes, skipped = build_notes(
                    resolve_occurrences(lemmas),
                    db,
                    keep_stopwords=flags.keep_stopwords,
                    keep_names=flags.keep_names,
                )
            elif args.dry_run:
                with AICache(Path(args.ai_cache), readonly=True) as cache:
                    print(
                        dry_run_text(
                            lemmas, db, cache, backend.model, budget.max_calls, lemmatizer, flags
                        )
                    )
                return 0
            else:
                with AICache(Path(args.ai_cache)) as cache:
                    notes, skipped, report = make_notes_with_ai(
                        lemmas, db, backend, cache, budget, lemmatizer, flags
                    )
    except (FileNotFoundError, OutdatedDatabaseError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except AICredentialsError as err:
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
    resolved = sum(n.ai_resolved for n in notes)
    examples = sum(n.example is not None for n in notes)
    print(
        f"Wrote {count} notes to {args.out} ({ambiguous} tagged ambiguous, "
        f"{resolved} tagged ai-resolved-ambiguity, {examples} with an example sentence)"
    )
    if report is not None:
        _report_ai(report, budget)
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
    p.add_argument(
        "--no-ai",
        action="store_true",
        help="no AI: ambiguous words take the top reading and cards get no example sentence",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be sent to the API, then exit without calling it or writing",
    )
    p.add_argument(
        "--max-api-calls",
        type=int,
        default=DEFAULT_MAX_API_CALLS,
        metavar="N",
        help=f"hard cap on API calls this run (default {DEFAULT_MAX_API_CALLS})",
    )
    p.add_argument(
        "--ai-cache", default=str(DEFAULT_CACHE_PATH), help="AI result cache (SQLite) path"
    )
    p.set_defaults(func=_cmd_deck)
    return parser


def main(argv: Sequence[str] | None = None, *, ai_backend: AIBackend | None = None) -> int:
    """Run the CLI. `ai_backend` replaces the Anthropic API (tests pass a fake)."""
    args = build_parser().parse_args(argv)
    code: int = _cmd_deck(args, ai_backend) if args.func is _cmd_deck else args.func(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
