"""The audio step of `ankimaker deck`: which clips each note needs, and attaching them (D38).

Single words are asked for with Wiktionary's stress and IPA (D36, D52). Example sentences have no
stress marks, so the voice chooses their stress.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from anki_flashcard_maker.audio.cache import AudioCache
from anki_flashcard_maker.audio.phonemes import syllable_count
from anki_flashcard_maker.audio.ssml import Clip
from anki_flashcard_maker.audio.synth import SynthOutcome, minimum_seconds, missing_clips
from anki_flashcard_maker.audio.voice import VoiceService
from anki_flashcard_maker.notes import NoteData, spoken_forms

# Average length of the cached AI sentences, for estimating those not written yet.
SENTENCE_CHARS_ESTIMATE = 40


@dataclass(slots=True)
class NoteClips:
    words: list[Clip] = field(default_factory=list)
    sentence: Clip | None = None

    @property
    def all(self) -> list[Clip]:
        return [*self.words, *([self.sentence] if self.sentence else [])]


@dataclass(slots=True)
class AudioPlan:
    notes: list[NoteClips] = field(default_factory=list)
    # Words of several syllables whose stress the voice chooses.
    unverified_stress: list[str] = field(default_factory=list)

    @property
    def clips(self) -> list[Clip]:
        """In note order, so a capped run gives complete cards first."""
        return [clip for note in self.notes for clip in note.all]


def plan_audio(notes: Sequence[NoteData], service: VoiceService, voice: str) -> AudioPlan:
    plan = AudioPlan()
    unverified: dict[str, None] = {}
    for note in notes:
        clips = NoteClips()
        for form in spoken_forms(note.entries):
            clip, stressed = service.word(voice, form, note.pronunciations.get(form, ()))
            if not stressed and syllable_count(form) > 1 and "ё" not in form.lower():
                unverified[form] = None
            clips.words.append(clip)
        if note.example:
            clips.sentence = service.sentence(voice, note.example.ru)
        plan.notes.append(clips)
    plan.unverified_stress = list(unverified)
    return plan


def attach_audio(
    notes: Sequence[NoteData], plan: AudioPlan, outcome: SynthOutcome
) -> tuple[list[Path], list[str]]:
    """Set each note's audio file names. Returns the files to pack into the deck, and the
    lemmas that miss one or more clips."""
    files: dict[Path, None] = {}
    incomplete: list[str] = []
    for note, clips in zip(notes, plan.notes, strict=True):
        said = zip(spoken_forms(note.entries), clips.words, strict=True)
        words = {form: outcome.files[c] for form, c in said if c in outcome.files}
        sentence = outcome.files.get(clips.sentence) if clips.sentence else None
        note.word_audio = {form: p.name for form, p in words.items()}
        note.sentence_audio = sentence.name if sentence else None
        files.update(dict.fromkeys([*words.values(), *([sentence] if sentence else [])]))
        if any(c not in outcome.files for c in clips.all):
            incomplete.append(note.lemma)
    return list(files), incomplete


def audio_dry_run_text(
    plan: AudioPlan,
    cache: AudioCache,
    voice: str,
    max_chars: int,
    per_minute: int | None,
    unwritten_sentences: int,
) -> str:
    """What the audio step would send, without calling the voice service or writing anything."""
    clips = list(dict.fromkeys(plan.clips))
    missing = missing_clips(clips, cache)
    requests = len(missing) + unwritten_sentences
    chars = sum(c.chars for c in missing) + unwritten_sentences * SENTENCE_CHARS_ESTIMATE
    about = "about " if unwritten_sentences else ""
    lines = [
        f"\nAudio with {voice}: {len(clips)} clip(s) known, {len(clips) - len(missing)} cached.",
        f"To send: {about}{requests} request(s), {about}{chars} character(s), "
        f"{'within' if chars <= max_chars else 'OVER'} the cap of {max_chars}; "
        f"at least {minimum_seconds(requests, per_minute) // 60} minute(s).",
    ]
    if unwritten_sentences:
        lines.append(
            f"{unwritten_sentences} example sentence(s) are not written yet and are counted "
            f"at {SENTENCE_CHARS_ESTIMATE} characters each."
        )
    lines.extend(f"  {clip.body}" for clip in missing)
    return "\n".join(lines)
