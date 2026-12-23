"""The audio step of `ankimaker deck`: which clips each note needs, and attaching them (D38).

Single words are sent as Wiktionary's IPA (D36). Example sentences are sent as plain text,
so the voice chooses their stress.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from anki_flashcard_maker.audio.cache import AudioCache
from anki_flashcard_maker.audio.phonemes import azure_ipa, syllable_count
from anki_flashcard_maker.audio.ssml import Clip, phoneme_body, text_body
from anki_flashcard_maker.audio.synth import SynthOutcome, minimum_seconds, missing_clips
from anki_flashcard_maker.normalize import strip_stress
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
    # Words of several syllables with no usable IPA: the voice chooses their stress.
    unverified_stress: list[str] = field(default_factory=list)

    @property
    def clips(self) -> list[Clip]:
        """In note order, so a capped run gives complete cards first."""
        return [clip for note in self.notes for clip in note.all]


def plan_audio(notes: Sequence[NoteData], voice: str) -> AudioPlan:
    plan = AudioPlan()
    unverified: dict[str, None] = {}
    for note in notes:
        clips = NoteClips()
        for form in spoken_forms(note.entries):
            text = strip_stress(form)
            ipa = azure_ipa(form, note.pronunciations.get(form, ()))
            if ipa is None and syllable_count(form) > 1 and "ё" not in form.lower():
                unverified[form] = None
            clips.words.append(Clip(voice, phoneme_body(text, ipa) if ipa else text_body(text)))
        if note.example:
            clips.sentence = Clip(voice, text_body(note.example.ru))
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
        words = [outcome.files[c] for c in clips.words if c in outcome.files]
        sentence = outcome.files.get(clips.sentence) if clips.sentence else None
        note.word_audio = tuple(p.name for p in words)
        note.sentence_audio = sentence.name if sentence else None
        files.update(dict.fromkeys([*words, *([sentence] if sentence else [])]))
        if any(c not in outcome.files for c in clips.all):
            incomplete.append(note.lemma)
    return list(files), incomplete


def audio_dry_run_text(
    plan: AudioPlan,
    cache: AudioCache,
    voice: str,
    max_chars: int,
    per_minute: int,
    unwritten_sentences: int,
) -> str:
    """What the audio step would send, without calling Azure or writing anything."""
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
