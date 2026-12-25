"""The `ankimaker` command line: lemmas, build-db, lookup, deck and audio-sample."""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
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
    make_notes_with_ai,
)
from anki_flashcard_maker.apkg import write_apkg
from anki_flashcard_maker.audio.cache import DEFAULT_AUDIO_DIR, AudioCache
from anki_flashcard_maker.audio.client import (
    DEFAULT_VOICE,
    AzureBackend,
)
from anki_flashcard_maker.audio.deck import attach_audio, audio_dry_run_text, plan_audio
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
    TTSRateLimited,
    TTSRefused,
    TTSRequestFailed,
    TTSVoiceRejected,
    VoiceService,
)
from anki_flashcard_maker.folders import (
    FolderError,
    require_deck,
    require_file,
    require_folder,
)
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import NoteData, build_notes, lang_name
from anki_flashcard_maker.pipeline import LemmaEntry, extract_lemmas
from anki_flashcard_maker.resolution import resolve_occurrences
from anki_flashcard_maker.usage import MonthlyLimitReached, SpendingError, limits_text, usage_text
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


def _listed(left_out: Sequence[tuple[str, str]]) -> str:
    return ", ".join(f"{lemma} ({reason})" for lemma, reason in left_out)


_NO_AI_WARNING = (
    "importing this deck removes existing sentences and their sound from those notes if they are "
    "already in Anki."
)
_WITHOUT_SENTENCES = (
    "No deck was written, and any existing file was left alone. Finished sentences are kept, so "
    "you can run it again. --no-ai makes a deck with no sentences, but importing that removes "
    "existing sentences and their sound from those notes if they are already in Anki."
)


class NoAudioError(Exception):
    """Some sound can't be made and the user hasn't agreed to go without it, or the voice doesn't
    exist, so there should be no deck (D44, D51)."""


_BLANK_AUDIO_WARNING = (
    "Importing this deck removes existing sound from those notes if they are already in Anki."
)
_WITHOUT_SOUND = (
    "No deck was written, and any existing file was left alone. Finished clips are kept, so you "
    "can run it again. To make the deck without the missing sound, add --allow-missing-sound: "
    "importing that deck removes existing sound from those notes if they are already in Anki. "
    "--no-audio leaves out all sound."
)


class _Sound:
    """The voice service for one deck, and whether it is working."""

    def __init__(self, service: VoiceService, args: argparse.Namespace) -> None:
        self.service = service
        self.voice = service.choose_voice(args.voice)
        self._args = args
        self._unavailable: str | None = None
        self._checked = False

    def check(self, notes: Sequence[NoteData]) -> None:
        """Called before each time the AI is paid, with the notes known so far. Raises NoAudioError
        if there would be no deck."""
        if not self._args.allow_missing_sound:
            self._require_room(notes)
        if not self._checked:
            self._check_service()
            self._checked = True

    def _require_room(self, notes: Sequence[NoteData]) -> None:
        """The words alone must fit. The sentences aren't written yet, so they can't be counted."""
        plan = plan_audio(notes, self.service, self.voice)
        words = [clip for note in plan.notes for clip in note.words]
        missing = missing_clips(words, AudioCache(Path(self._args.audio_cache)))
        chars = sum(clip.chars for clip in missing)
        if chars > self._args.max_tts_chars:
            room = f"--max-tts-chars allows {self._args.max_tts_chars}"
            raise self._no_room(chars, room)
        billed = sum(self.service.billable(self.service.request(clip)) for clip in missing)
        left = self.service.left_this_month()
        if left is not None and billed > left:
            raise self._no_room(billed, f"this month's limit has {left} left")

    def _no_room(self, chars: int, room: str) -> NoAudioError:
        return NoAudioError(
            f"the words alone need {chars} characters of sound, but {room}, so it stopped before "
            f"paying the AI for sentences. {_WITHOUT_SOUND}"
        )

    def _check_service(self) -> None:
        try:
            self.service.check(self.voice)
        except TTSVoiceRejected as err:
            raise self._wrong_voice(str(err)) from None
        except (
            TTSCredentialsError,
            TTSRateLimited,
            TTSRefused,
            TTSRequestFailed,
            MonthlyLimitReached,
        ) as err:
            if not self._args.allow_missing_sound:
                raise NoAudioError(
                    f"sound isn't working, so nothing was sent to the AI ({err}). {_WITHOUT_SOUND}"
                ) from None
            self._unavailable = str(err)
            print(f"Sound isn't working, going on without it: {err}", file=sys.stderr)

    def _wrong_voice(self, reason: str) -> NoAudioError:
        return NoAudioError(f"{reason}: check --voice or AZURE_SPEECH_VOICE. No deck was written.")

    def add_to(self, notes: list[NoteData]) -> tuple[list[Path], SynthOutcome, CharBudget]:
        """Make or reuse the audio for `notes`; returns the files to pack into the deck."""
        plan = plan_audio(notes, self.service, self.voice)
        budget = CharBudget(self._args.max_tts_chars)
        outcome = synthesize(
            plan.clips,
            self.service,
            AudioCache(Path(self._args.audio_cache)),
            budget,
            progress=_audio_progress(self.service),
            on_wait=_audio_wait(self.service),
            unavailable=self._unavailable,
        )
        if self.voice in outcome.rejected_voices:
            raise self._wrong_voice(
                next(r for c, r in outcome.failed.items() if c.voice == self.voice)
            )
        media, incomplete = attach_audio(notes, plan, outcome)
        if plan.unverified_stress:
            print(
                "No usable Wiktionary IPA, so the voice chose the stress: "
                + ", ".join(plan.unverified_stress),
                file=sys.stderr,
            )
        if outcome.capped:
            print(
                f"--max-tts-chars reached: {len(outcome.capped)} clip(s) not made",
                file=sys.stderr,
            )
        for clip, reason in outcome.failed.items():
            if reason != outcome.stopped:
                print(f"Audio failed ({reason}): {clip.body}", file=sys.stderr)
        if incomplete:
            print(
                f"Audio missing on {len(incomplete)} note(s): {', '.join(incomplete)}",
                file=sys.stderr,
            )
            if not self._args.allow_missing_sound:
                raise NoAudioError(_why_missing(outcome))
            print(
                f"{_BLANK_AUDIO_WARNING} Run again to fill the gaps; finished clips are cached.",
                file=sys.stderr,
            )
        return media, outcome, budget


def _why_missing(outcome: SynthOutcome) -> str:
    if outcome.error is not None:
        return f"{outcome.error}. {_WITHOUT_SOUND}"
    reasons = list(dict.fromkeys(outcome.failed.values()))
    if outcome.capped:
        reasons.append("--max-tts-chars reached")
    what = "some audio could not be made" if outcome.files else "no audio could be made"
    return f"{what} ({'; '.join(reasons)}). {_WITHOUT_SOUND}"


def _cmd_deck(
    args: argparse.Namespace, ai_backend: AIBackend | None, tts_backend: VoiceService | None
) -> int:
    try:
        sound = None if args.no_audio else _Sound(tts_backend or AzureBackend(), args)
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if not (args.no_ai and args.no_audio) and _print_spending(limits_text):
        return 1
    if not args.dry_run:
        try:
            require_deck(Path(args.out))
            if not args.no_ai:
                require_file(Path(args.ai_cache), "keeping the sentences")
            if sound is not None:
                require_folder(Path(args.audio_cache), "keeping the sound")
        except FolderError as err:
            return _folder_error(err)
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
                    ai_text, notes = dry_run_text(
                        lemmas, db, cache, backend.model, budget.max_calls, lemmatizer, flags
                    )
                print(ai_text)
                skipped = []
            else:
                with AICache(Path(args.ai_cache)) as cache:
                    notes, skipped, report = make_notes_with_ai(
                        lemmas,
                        db,
                        backend,
                        cache,
                        budget,
                        lemmatizer,
                        flags,
                        before_paying=None if sound is None else sound.check,
                    )
    except (FileNotFoundError, OutdatedDatabaseError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except AIStopped as err:
        print(f"error: {err}. {_WITHOUT_SENTENCES}", file=sys.stderr)
        return 1
    except (AICredentialsError, NoAudioError, SpendingError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if args.dry_run:
        if args.no_ai:
            print("Dry run: nothing is sent and no deck is written.")
        if sound is not None:
            unwritten = 0 if args.no_ai else sum(n.example is None for n in notes)
            print(
                audio_dry_run_text(
                    plan_audio(notes, sound.service, sound.voice),
                    AudioCache(Path(args.audio_cache)),
                    sound.voice,
                    args.max_tts_chars,
                    sound.service.requests_per_minute,
                    unwritten,
                )
            )
        return _print_spending(usage_text)
    if skipped:
        print(
            f"Skipped {len(skipped)} words with no Wiktionary entry: {', '.join(skipped)}",
            file=sys.stderr,
        )
    if not notes and report is not None and report.left_out:
        print(
            f"error: the AI gave no valid sentence for any word: {_listed(report.left_out)}. "
            f"{_WITHOUT_SENTENCES}",
            file=sys.stderr,
        )
        return 1
    if not notes:
        print("error: no notes to write", file=sys.stderr)
        return 1
    media: list[Path] = []
    audio: tuple[SynthOutcome, CharBudget] | None = None
    if args.no_ai:
        print(f"No sentences (--no-ai): {_NO_AI_WARNING}", file=sys.stderr)
    if sound is None:
        print(f"No audio (--no-audio). {_BLANK_AUDIO_WARNING}", file=sys.stderr)
    else:
        try:
            media, outcome, chars = sound.add_to(notes)
        except (NoAudioError, SpendingError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        audio = outcome, chars
    try:
        count = write_apkg(notes, Path(args.out), args.deck_name, media, autoplay=args.autoplay)
    except (OSError, sqlite3.Error) as err:  # genanki puts the deck together in a database
        print(
            f"error: the deck couldn't be saved to {args.out} ({err}). Any existing file was left "
            "alone. Finished sentences and clips are kept, so you can run it again",
            file=sys.stderr,
        )
        return 1
    ambiguous = sum(n.ambiguous for n in notes)
    resolved = sum(n.ai_resolved for n in notes)
    examples = sum(n.example is not None for n in notes)
    print(
        f"Wrote {count} notes to {args.out} ({ambiguous} tagged ambiguous, "
        f"{resolved} tagged ai-resolved-ambiguity, {examples} with an example sentence)"
    )
    if report is not None:
        _report_ai(report, budget)
    if sound is not None and audio is not None:
        print(f"Voice: {sound.voice}; {len(media)} audio file(s) in the deck")
        _report_synth(*audio)
    if report is not None or audio is not None:
        _print_spending(usage_text)
    if report is not None and report.left_out:  # last, so that it isn't missed
        print(
            f"Left out of the deck, because the AI gave no valid sentence: "
            f"{_listed(report.left_out)}. If they are already in Anki, those cards aren't changed. "
            "Run it again to ask for them again.",
            file=sys.stderr,
        )
    return 0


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
