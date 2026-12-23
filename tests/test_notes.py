from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import (
    FIELDS,
    CardExample,
    NoteData,
    build_notes,
    headword,
    render_fields,
    short_answer,
    shorten_gloss,
    word_count,
)
from anki_flashcard_maker.pipeline import extract_lemmas
from anki_flashcard_maker.resolution import resolve_occurrences
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB
from anki_flashcard_maker.wiktionary.models import ChainLink, Entry, Example


@pytest.fixture
def db(db_path: Path) -> Iterator[WiktionaryDB]:
    with WiktionaryDB(db_path) as handle:
        yield handle


def notes_for(
    text: str, lemmatizer: Lemmatizer, db: WiktionaryDB
) -> tuple[dict[str, NoteData], list[str]]:
    notes, skipped = build_notes(resolve_occurrences(extract_lemmas(text, lemmatizer)), db)
    return {n.lemma: n for n in notes}, skipped


def test_ambiguous_takes_top_reading_and_is_tagged(
    lemmatizer: Lemmatizer, db: WiktionaryDB
) -> None:
    notes, _ = notes_for("Мы стали делать.", lemmatizer, db)
    assert notes["стать"].ambiguous
    assert "сталь" not in notes
    assert not notes["делать"].ambiguous


def test_ambiguous_merges_with_same_lemma(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Мы стали учителями. Он хочет стать врачом.", lemmatizer, db)
    note = notes["стать"]
    assert note.ambiguous
    assert note.occurrences[0].sentence == "Мы стали учителями."


def test_homographs_share_one_note(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Это замок.", lemmatizer, db)
    fields = render_fields(notes["замок"])
    assert fields["Lemma"] == "за́мок / замо́к"
    assert fields["PosBadge"] == '<span class="pos">n</span>'  # shown once
    assert fields["AspectPair"] == ""
    assert fields["PresentForms"] == ""
    # First meaning of each entry, joined.
    assert fields["Answer"] == "castle / lock"
    assert "castle" in fields["Etymology"]
    assert "keystone" in fields["Etymology"]


def test_verb_front(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Он находит ключ.", lemmatizer, db)
    fields = render_fields(notes["находить"])
    assert fields["Lemma"] == "находи́ть"
    assert fields["PosBadge"] == '<span class="pos">v</span>'
    assert 'находи́ть</span> <span class="asp">impf</span>' in fields["AspectPair"]
    assert 'найти́</span> <span class="asp">pf</span>' in fields["AspectPair"]
    for text in ("я</span> нахожу́", "ты</span> нахо́дишь", "они</span> нахо́дят"):
        assert text in fields["PresentForms"]
    assert fields["Answer"] == "find"
    # D33: Wiktionary's example ("Временами на меня находит вдохновение") is not used.
    assert fields["Example"] == ""
    assert fields["ExampleTranslation"] == ""
    assert fields["ExampleSource"] == ""


def test_perfective_lemma_shows_imperfective_forms_first(
    lemmatizer: Lemmatizer, db: WiktionaryDB
) -> None:
    notes, _ = notes_for("Он найти.", lemmatizer, db)
    fields = render_fields(notes["найти"])
    assert fields["AspectPair"].index("находи́ть") < fields["AspectPair"].index("найти́")
    assert "нахожу́" in fields["PresentForms"]  # looked up from the impf partner


def test_etymology_parts_with_their_glosses(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Он находит.", lemmatizer, db)
    note = notes["находить"]
    assert note.part_glosses["на-"][0] == "(with verbs) onto, upon"
    assert note.part_glosses["ходи́ть"][0] == "to go, to walk"
    ety = render_fields(note)["Etymology"]
    assert "<li>(figuratively) to think, to consider</li>" in ety
    assert '<div class="part-head">на-</div>' in ety
    assert "<li>to go, to walk</li>" in ety
    assert "chain" not in ety  # parts replace the ancestor chain
    assert "Etymology unknown" not in ety


def test_etymology_chain_and_cognates_shown_once(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Я знаю.", lemmatizer, db)
    ety = render_fields(notes["знать"])["Etymology"]
    assert (
        'Old East Slavic <i>знати</i> <span class="arrow">←</span> Proto-Slavic <i>*znati</i>'
        in ety
    )
    assert "Proto-Indo-European <i>*ǵnéh₃t</i>" in ety
    assert "English <i>know</i>" in ety
    # verb, noun and adv share one etymology: shown once, after the verb's meanings.
    assert ety.count('class="chain"') == 1
    assert ety.count('class="ety-entry"') == 3


def test_etymology_unknown_and_empty_fields() -> None:
    entry = Entry("тест", "те́ст", "noun", None, None, None, ("a <test>", "to try"))
    fields = render_fields(NoteData("тест", (entry,)))
    assert "Etymology unknown" in fields["Etymology"]
    assert "<li>a &lt;test&gt;</li>" in fields["Etymology"]  # meanings still shown
    assert fields["Answer"] == "a &lt;test&gt;"
    assert fields["Example"] == ""
    assert fields["ExampleTranslation"] == ""


def test_pos_badges() -> None:
    def badge(*pos: str) -> str:
        entries = tuple(Entry("w", "w", p, None, None, None, ("g",)) for p in pos)
        return render_fields(NoteData("w", entries))["PosBadge"]

    assert badge("verb") == '<span class="pos">v</span>'
    assert badge("adj") == '<span class="pos">adj</span>'
    assert badge("adv") == '<span class="pos">adv</span>'
    assert badge("num") == ""
    assert badge("verb", "noun", "verb") == '<span class="pos">v</span><span class="pos">n</span>'


def test_short_answer() -> None:
    def e(*glosses: str) -> Entry:
        return Entry("w", "w", "noun", None, None, None, glosses)

    assert short_answer([e("to find", "to think")]) == "find"
    assert short_answer([e("castle"), e("lock")]) == "castle / lock"
    assert short_answer([e("to make, to do"), e("to make")]) == "make"  # shown once
    assert short_answer([e("today")]) == "today"  # only a leading "to " is removed


def test_short_answer_cuts_glosses() -> None:
    def e(*glosses: str) -> Entry:
        return Entry("w", "w", "noun", None, None, None, glosses)

    assert short_answer([e("(figuratively) to think, to consider")]) == "think"
    assert short_answer([e("(with verbs) onto, upon (of motion)")]) == "onto"
    assert short_answer([e("to postpone, to delay, to defer")]) == "postpone"
    assert short_answer([e("lock (fastener that opens with a key)")]) == "lock"
    assert short_answer([e("to know: to be familiar with")]) == "know"
    assert shorten_gloss("(only a qualifier)") == "(only a qualifier)"  # nothing left: keep
    assert shorten_gloss(": odd") == ": odd"
    assert shorten_gloss(", odd") == ", odd"
    assert shorten_gloss("five (5)") == "five"


def test_short_answer_for_real_entries(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Я знаю этот замок.", lemmatizer, db)
    assert render_fields(notes["знать"])["Answer"] == "know / nobility / it seems"
    assert render_fields(notes["замок"])["Answer"] == "castle / lock"


def test_word_count() -> None:
    assert word_count("Я зна́ю, где он живёт.") == 5
    assert word_count("Он — врач и учитель.") == 4  # the dash is not a word


def test_only_the_ai_example_is_shown() -> None:
    wikt = Example("Это пример из словаря, пять слов.", "A dictionary example.")
    entry = Entry("тест", "те́ст", "noun", None, None, None, ("test",), examples=(wikt,))
    fields = render_fields(NoteData("тест", (entry,)))
    assert fields["Example"] == fields["ExampleTranslation"] == fields["ExampleSource"] == ""
    note = NoteData("тест", (entry,), example=CardExample("Это мой тест.", "This is my test."))
    fields = render_fields(note)
    assert fields["Example"] == "Это мой тест."
    assert fields["ExampleTranslation"] == "This is my test."
    assert fields["ExampleSource"] == "ai"
    assert fields["WordAudio"] == fields["SentenceAudio"] == ""
    assert list(fields) == list(FIELDS)


def test_words_without_entry_are_skipped(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, skipped = notes_for("Кошка идёт.", lemmatizer, db)
    assert skipped == ["кошка"]
    assert list(notes) == ["идти"]


def test_stopword_after_choosing_reading_is_dropped(
    lemmatizer: Lemmatizer, db: WiktionaryDB
) -> None:
    # для is ambiguous (also длить) so the lemmas filter keeps it; its top reading is a stopword.
    assert any(le.ambiguous for le in extract_lemmas("для", lemmatizer))
    notes, skipped = notes_for("для", lemmatizer, db)
    assert notes == {}
    assert skipped == []


def test_html_is_escaped() -> None:
    entry = Entry(
        word="тест",
        stressed="те́<st>",
        pos="noun",
        etymology_number=None,
        etymology_text="From x",
        aspect=None,
        glosses=("a <test>",),
        chain=(ChainLink("de", "<b>"),),
    )
    example = CardExample("Это <b>пример</b> из пяти слов.", "A & B")
    fields = render_fields(NoteData("тест", (entry,), example=example))
    assert fields["Lemma"] == "те́&lt;st&gt;"
    assert "German <i>&lt;b&gt;</i>" in fields["Etymology"]
    assert fields["Example"] == "Это &lt;b&gt;пример&lt;/b&gt; из пяти слов."
    assert fields["ExampleTranslation"] == "A &amp; B"


def test_headword_keeps_distinct_marked_forms() -> None:
    def e(stressed: str) -> Entry:
        return Entry("w", stressed, "noun", None, None, None, ())

    assert headword([e("ста́ть"), e("стать")]) == "ста́ть"
    assert headword([e("пять")]) == "пять"
    assert headword([e("за́мок"), e("замо́к"), e("за́мок")]) == "за́мок / замо́к"


def test_chosen_name_is_dropped(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    # найду: найти (verb) or the name Найда. If Найда were chosen, the name filter drops it.
    (le,) = extract_lemmas("Я найду.", lemmatizer)
    assert le.ambiguous
    name = next(o for o in le.options if o.lemma != "найти")
    assert name.is_name
    resolved = resolve_occurrences([le], {("найду", "Я найду."): name.lemma})
    assert resolved[0].how == "ai"
    notes, skipped = build_notes(resolved, db)
    assert notes == [] and skipped == []
    notes, skipped = build_notes(resolved, db, keep_names=True)
    assert skipped == [name.lemma]  # kept, but it has no Wiktionary entry
