"""The `ankimaker` command line: lemmas, build-db, lookup, deck, audio-sample and web."""

from __future__ import annotations

import argparse
import contextlib
import shutil
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from anki_flashcard_maker.ai.batch import CallBudget
from anki_flashcard_maker.ai.cache import DEFAULT_CACHE_PATH, AICache
from anki_flashcard_maker.ai.client import AIBackend, AICredentialsError, AnthropicBackend
from anki_flashcard_maker.ai.deck import (
    AIReport,
    AIStopped,
    FilterFlags,
    dry_run_text,
)
from anki_flashcard_maker.audio.cache import DEFAULT_AUDIO_DIR, AudioCache
from anki_flashcard_maker.audio.client import (
    DEFAULT_VOICE,
    AzureBackend,
)
from anki_flashcard_maker.audio.deck import audio_dry_run_text, plan_audio
from anki_flashcard_maker.audio.sample import SAMPLE_TEXTS, SAMPLE_VOICES, Sample, plan_samples
from anki_flashcard_maker.audio.synth import (
    DEFAULT_MAX_TTS_CHARS,
    CharBudget,
    OnWait,
    Progress,
    SynthOutcome,
    minimum_seconds,
    missing_clips,
    synthesize,
)
from anki_flashcard_maker.audio.voice import (
    TTSCredentialsError,
    VoiceService,
)
from anki_flashcard_maker.folders import (
    FolderError,
    require_folder,
)
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.making import (
    DEFAULT_MAX_API_CALLS,
    WITHOUT_SENTENCES,
    DeckOptions,
    NoAudioError,
    NoNotesError,
    SaveError,
    Sound,
    Watcher,
    check_folders,
    listed,
    make_deck,
)
from anki_flashcard_maker.notes import build_notes, lang_name
from anki_flashcard_maker.pipeline import LemmaEntry, extract_lemmas
from anki_flashcard_maker.resolution import resolve_occurrences
from anki_flashcard_maker.usage import SpendingError, limits_text, usage_text
from anki_flashcard_maker.web.jobs import AlreadyRunning, Workshop
from anki_flashcard_maker.web.server import (
    DEFAULT_PORT,
    create_app,
    listen,
    open_browser,
    server_for,
)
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


class _Printer(Watcher):
    """Prints how a deck is going."""

    def __init__(self, service: VoiceService | None) -> None:
        if service is not None:
            self._progress = _audio_progress(service)
            self._wait = _audio_wait(service)

    def notice(self, text: str) -> None:
        print(text, file=sys.stderr)

    def clip_done(self, done: int, total: int) -> None:
        self._progress(done, total)

    def waiting(self, seconds: float, asked: float | None) -> None:
        self._wait(seconds, asked)


def _cmd_deck(
    args: argparse.Namespace, ai_backend: AIBackend | None, tts_backend: VoiceService | None
) -> int:
    options = DeckOptions(
        out=Path(args.out),
        deck_name=args.deck_name,
        db=Path(args.db),
        ai_cache=Path(args.ai_cache),
        audio_cache=Path(args.audio_cache),
        flags=FilterFlags(keep_stopwords=args.keep_stopwords, keep_names=args.keep_names),
        no_ai=args.no_ai,
        allow_missing_sound=args.allow_missing_sound,
        autoplay=args.autoplay,
    )
    service = None if args.no_audio else tts_backend or AzureBackend()
    watcher = _Printer(service)
    chars = CharBudget(args.max_tts_chars)
    sound: Sound | None = None
    try:
        if service is not None:
            sound = Sound(service, options, voice=args.voice, chars=chars, watcher=watcher)
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if not (args.no_ai and args.no_audio) and _print_spending(limits_text):
        return 1
    if not args.dry_run:
        try:
            check_folders(options, sound=sound is not None)
        except FolderError as err:
            return _folder_error(err)
    text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    ai = ai_backend or AnthropicBackend()
    if args.dry_run:
        return _dry_run(text, options, ai, sound, args.max_api_calls)
    calls = CallBudget(args.max_api_calls)
    try:
        result = make_deck(text, options, ai=ai, sound=sound, calls=calls, watcher=watcher)
    except AIStopped as err:
        print(f"error: {err}. {WITHOUT_SENTENCES}", file=sys.stderr)
        return 1
    except (
        FileNotFoundError,
        OutdatedDatabaseError,
        AICredentialsError,
        NoAudioError,
        NoNotesError,
        SaveError,
        SpendingError,
    ) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    notes, report = result.notes, result.report
    ambiguous = sum(n.ambiguous for n in notes)
    resolved = sum(n.ai_resolved for n in notes)
    examples = sum(n.example is not None for n in notes)
    print(
        f"Wrote {len(notes)} notes to {args.out} ({ambiguous} tagged ambiguous, "
        f"{resolved} tagged ai-resolved-ambiguity, {examples} with an example sentence)"
    )
    if report is not None:
        _report_ai(report, calls)
    if sound is not None and result.outcome is not None:
        print(f"Voice: {sound.voice}; {len(result.media)} audio file(s) in the deck")
        _report_synth(result.outcome, chars)
    if report is not None or sound is not None:
        _print_spending(usage_text)
    if report is not None and report.left_out:  # last, so that it isn't missed
        print(
            f"Left out of the deck, because the AI gave no valid sentence: "
            f"{listed(report.left_out)}. If they are already in Anki, those cards aren't changed. "
            "Run it again to ask for them again.",
            file=sys.stderr,
        )
    return 0


def _dry_run(
    text: str, options: DeckOptions, ai: AIBackend, sound: Sound | None, max_calls: int
) -> int:
    lemmatizer, flags = Lemmatizer(), options.flags
    lemmas = extract_lemmas(
        text, lemmatizer, keep_stopwords=flags.keep_stopwords, keep_names=flags.keep_names
    )
    try:
        with WiktionaryDB(options.db) as db:
            if options.no_ai:
                notes, _ = build_notes(
                    resolve_occurrences(lemmas),
                    db,
                    keep_stopwords=flags.keep_stopwords,
                    keep_names=flags.keep_names,
                )
                print("Dry run: nothing is sent and no deck is written.")
            else:
                with AICache(options.ai_cache, readonly=True) as cache:
                    ai_text, notes = dry_run_text(
                        lemmas, db, cache, ai.model, max_calls, lemmatizer, flags
                    )
                print(ai_text)
    except (FileNotFoundError, OutdatedDatabaseError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if sound is not None:
        unwritten = 0 if options.no_ai else sum(n.example is None for n in notes)
        print(
            audio_dry_run_text(
                plan_audio(notes, sound.service, sound.voice),
                AudioCache(options.audio_cache),
                sound.voice,
                sound.chars.max_chars,
                sound.service.requests_per_minute,
                unwritten,
            )
        )
    return _print_spending(usage_text)


def _folder_error(err: FolderError) -> int:
    print(f"error: {err}. Nothing was sent or written.", file=sys.stderr)
    return 1


def _print_spending(text: Callable[[], str]) -> int:
    """Print a line about the limits; 1 if they or the usage record can't be trusted."""
    try:
        print(text())
    except SpendingError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


def _audio_wait(service: VoiceService) -> OnWait:
    def show(seconds: float, asked: float | None) -> None:
        note = f" (it asked for {asked:.0f})" if asked is not None and asked > seconds else ""
        print(
            f"{service.label}'s rate limit was reached: waiting {seconds:.0f} seconds before "
            f"trying again{note}",
            file=sys.stderr,
        )

    return show


def _audio_progress(service: VoiceService) -> Progress:
    def show(done: int, total: int) -> None:
        minutes = minimum_seconds(total, service.requests_per_minute) // 60
        if done == 1 and minutes:
            print(
                f"Making {total} audio clips; {service.label}'s rate limit makes this take "
                f"at least {minutes} minute(s)",
                file=sys.stderr,
            )
        if done % 20 == 0 or done == total:
            print(f"Audio: {done} of {total}", file=sys.stderr)

    return show


def _report_synth(outcome: SynthOutcome, budget: CharBudget) -> None:
    print(
        f"Audio: {budget.used} character(s) sent of {budget.max_chars} allowed, in "
        f"{outcome.requests} request(s); {outcome.hits} cache hit(s)"
    )
    if outcome.stopped:
        print(f"Audio stopped early: {outcome.stopped}", file=sys.stderr)


def _compare_marks(samples: Sequence[Sample], outcome: SynthOutcome) -> str | None:
    """Whether the stress mark changed the audio at all, compared byte for byte."""
    by_key = {(s.text, s.clip.voice, s.variant): s.clip for s in samples}
    pairs = [
        (outcome.files[by_key[text, voice, "plain"]], outcome.files[clip])
        for (text, voice, variant), clip in by_key.items()
        if variant == "mark"
        and clip in outcome.files
        and by_key[text, voice, "plain"] in outcome.files
    ]
    if not pairs:
        return None
    same = sum(a.read_bytes() == b.read_bytes() for a, b in pairs)
    return (
        f"Stress marks: {same} of {len(pairs)} 'mark' files are identical to 'plain' "
        "(identical means the mark was ignored; different proves nothing, so listen)"
    )


def _cmd_audio_sample(args: argparse.Namespace, tts_backend: VoiceService | None) -> int:
    if _print_spending(limits_text):
        return 1
    texts = [str(t) for t in args.texts]
    if args.file:
        texts += Path(args.file).read_text(encoding="utf-8").splitlines()
    texts = [t.strip() for t in texts if t.strip()] or list(SAMPLE_TEXTS)
    try:
        with WiktionaryDB(Path(args.db)) as db:
            samples, without_ipa = plan_samples(texts, args.voice or SAMPLE_VOICES, db)
    except (FileNotFoundError, OutdatedDatabaseError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if without_ipa:
        print(f"No usable Wiktionary IPA for: {', '.join(without_ipa)}", file=sys.stderr)
    cache = AudioCache(Path(args.audio_cache))
    clips = [s.clip for s in samples]
    if args.dry_run:
        missing = missing_clips(clips, cache)
        for s in samples:
            print(f"{s.file_name}  ({s.clip.chars} characters)  {s.clip.body}")
        print(
            f"Dry run: nothing is sent or written. {len(missing)} request(s), "
            f"{sum(c.chars for c in missing)} character(s) of {args.max_tts_chars} allowed"
        )
        return 0
    try:
        require_folder(Path(args.audio_cache), "keeping the sound")
        require_folder(Path(args.out), "the samples")
    except FolderError as err:
        return _folder_error(err)
    budget = CharBudget(args.max_tts_chars)
    service = tts_backend or AzureBackend()
    try:
        outcome = synthesize(
            clips,
            service,
            cache,
            budget,
            progress=_audio_progress(service),
            on_wait=_audio_wait(service),
        )
        if outcome.error is not None:
            raise outcome.error
    except (TTSCredentialsError, SpendingError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written = 0
    for s in samples:
        if s.clip in outcome.files:
            shutil.copyfile(outcome.files[s.clip], out / s.file_name)
            written += 1
        else:
            reason = outcome.failed.get(s.clip, "--max-tts-chars reached")
            print(f"Not made: {s.file_name} ({reason})", file=sys.stderr)
    print(f"Wrote {written} of {len(samples)} samples to {out}/")
    _report_synth(outcome, budget)
    if comparison := _compare_marks(samples, outcome):
        print(comparison)
    return 0 if written == len(samples) else 1


def _cmd_web(args: argparse.Namespace) -> int:
    try:
        with WiktionaryDB(Path(args.db)):
            pass
    except (FileNotFoundError, OutdatedDatabaseError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    try:
        sock = listen(args.port)
    except OSError as err:
        print(
            f"error: port {args.port} can't be used ({err.strerror}). If the page is already "
            f"running, open http://localhost:{args.port}. If not, choose another with --port",
            file=sys.stderr,
        )
        return 1
    with sock:
        try:
            workshop = Workshop(
                db=Path(args.db),
                ai_cache=Path(args.ai_cache),
                audio_cache=Path(args.audio_cache),
            )
        except AlreadyRunning:
            print("error: the page is already running, on another port", file=sys.stderr)
            return 1
        url = f"http://localhost:{sock.getsockname()[1]}"
        print(f"The page is at {url}\nLeave this window open. Press Ctrl-C to stop.", flush=True)
        if not args.no_browser:
            threading.Thread(target=open_browser, args=(url,), daemon=True).start()
        server = server_for(create_app(workshop, sock.getsockname()[1]))
        with contextlib.suppress(KeyboardInterrupt):
            server.run(sockets=[sock])
    print("Stopped.")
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
        help="no AI: ambiguous words take the top reading and cards get no example sentence. "
        "Importing the deck removes existing sentences and their sound from those notes if they "
        "are already in Anki",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be sent to the AI and to Azure, then exit without sending or writing",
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
    p.add_argument("--no-audio", action="store_true", help="make cards without sound")
    p.add_argument(
        "--allow-missing-sound",
        action="store_true",
        help="write the deck even if some sound can't be made (default: write no deck). Importing "
        "it removes existing sound from those notes if they are already in Anki",
    )
    p.add_argument(
        "--autoplay",
        action="store_true",
        help="let Anki play the audio by itself (default: only when a play button is clicked)",
    )
    p.add_argument(
        "--voice",
        help=f"Azure voice (default: AZURE_SPEECH_VOICE from .env, else {DEFAULT_VOICE})",
    )
    _add_audio_limits(p)
    p.set_defaults(func=_cmd_deck)

    p = sub.add_parser(
        "audio-sample", help="make sample MP3s to judge the voice and stress before making decks"
    )
    p.add_argument("texts", nargs="*", help="words or quoted sentences (default: a built-in list)")
    p.add_argument("--file", help="text file with one word or sentence per line")
    p.add_argument("--out", default="audio-samples", help="folder for the MP3s")
    p.add_argument(
        "--voice",
        action="append",
        help=f"Azure voice; repeat to compare (default {' and '.join(SAMPLE_VOICES)})",
    )
    p.add_argument("--db", default=str(DEFAULT_DB_PATH), help="database path")
    p.add_argument(
        "--dry-run", action="store_true", help="show what would be sent, without calling Azure"
    )
    _add_audio_limits(p)
    p.set_defaults(func=_cmd_audio_sample)

    p = sub.add_parser("web", help="open the web page, which only this computer can reach")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}")
    p.add_argument("--no-browser", action="store_true", help="don't open a browser")
    p.add_argument("--db", default=str(DEFAULT_DB_PATH), help="database path")
    p.add_argument(
        "--ai-cache", default=str(DEFAULT_CACHE_PATH), help="AI result cache (SQLite) path"
    )
    p.add_argument("--audio-cache", default=str(DEFAULT_AUDIO_DIR), help="folder of cached MP3s")
    p.set_defaults(func=_cmd_web)
    return parser


def _add_audio_limits(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--max-tts-chars",
        type=int,
        default=DEFAULT_MAX_TTS_CHARS,
        metavar="N",
        help=f"hard cap on characters sent to Azure this run (default {DEFAULT_MAX_TTS_CHARS})",
    )
    p.add_argument("--audio-cache", default=str(DEFAULT_AUDIO_DIR), help="folder of cached MP3s")


def main(
    argv: Sequence[str] | None = None,
    *,
    ai_backend: AIBackend | None = None,
    tts_backend: VoiceService | None = None,
) -> int:
    """Run the CLI. The backends replace the Anthropic API and Azure (tests pass fakes)."""
    args = build_parser().parse_args(argv)
    if args.command == "deck":
        return _cmd_deck(args, ai_backend, tts_backend)
    if args.command == "audio-sample":
        return _cmd_audio_sample(args, tts_backend)
    code: int = args.func(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
