from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from anki_flashcard_maker.wiktionary.load import (
    build_db,
    iter_entries,
    parse_entry,
    strip_etymology_tree,
)
from anki_flashcard_maker.wiktionary.models import (
    Ancestor,
    AspectPartner,
    ChainLink,
    Cognate,
    Entry,
    Example,
    PieForm,
    PresentForms,
)

FIXTURE = Path(__file__).parent / "fixtures" / "kaikki_sample.jsonl"


@pytest.fixture(scope="module")
def entries() -> list[Entry]:
    return list(iter_entries(FIXTURE))


def find(entries: list[Entry], word: str, pos: str | None = None) -> list[Entry]:
    return [e for e in entries if e.word == word and (pos is None or e.pos == pos)]


def test_form_of_only_entries_are_skipped(entries: list[Entry]) -> None:
    assert len(entries) == 19  # 23 fixture lines minus стали x2, замок verb, пять verb
    assert find(entries, "стали") == []
    assert find(entries, "замок", "verb") == []
    assert all(e.glosses for e in entries)
    assert all(len(e.raw_glosses) == len(e.glosses) for e in entries)


def test_delat_has_perfective_partner(entries: list[Entry]) -> None:
    (delat,) = find(entries, "делать")
    assert delat.stressed == "де́лать"
    assert delat.aspect == "impf"
    assert delat.aspect_partners == (AspectPartner("сде́лать", "perfective"),)


def test_idti_is_imperfective_with_partner_from_data(entries: list[Entry]) -> None:
    (idti,) = find(entries, "идти")
    assert idti.aspect == "impf"
    assert idti.aspect_partners == (AspectPartner("пойти́", "perfective"),)


def test_ispolzovat_is_biaspectual(entries: list[Entry]) -> None:
    (verb,) = find(entries, "использовать")
    assert verb.aspect == "biaspectual"
    assert verb.aspect_partners == ()


def test_stat_verb_has_no_canonical_form_but_keeps_wiktionary_stress(entries: list[Entry]) -> None:
    (verb,) = find(entries, "стать", "verb")
    assert verb.stressed == "ста́ть"
    assert verb.aspect == "pf"
    assert verb.aspect_partners == (AspectPartner("станови́ться", "imperfective"),)


def test_stat_and_stal_are_separate_lemmas(entries: list[Entry]) -> None:
    assert {e.pos for e in find(entries, "стать")} == {"verb", "noun"}
    assert len(find(entries, "сталь")) == 1


def test_zamok_homographs_are_two_entries_with_different_etymology(entries: list[Entry]) -> None:
    castle, lock = find(entries, "замок", "noun")
    assert {castle.stressed, lock.stressed} == {"за́мок", "замо́к"}
    assert (castle.etymology_number, lock.etymology_number) == (1, 2)
    assert castle.etymology_text != lock.etymology_text
    assert "Polish" in (castle.etymology_text or "")
    assert "Proto-Slavic" in (lock.etymology_text or "")


def test_etymology_tree_diagram_is_stripped_from_real_entry(entries: list[Entry]) -> None:
    castle, _ = find(entries, "замок", "noun")
    assert castle.etymology_text is not None
    assert "Etymology tree" not in castle.etymology_text
    assert castle.etymology_text.startswith("Borrowed from Polish zamek")
    assert all("Etymology tree" not in (e.etymology_text or "") for e in entries)


def test_strip_etymology_tree_removes_only_the_diagram() -> None:
    text = (
        "Etymology tree\nProto-Slavic *x\nOld East Slavic х (x)\nRussian х\n"
        "Inherited from Old East Slavic х."
    )
    assert strip_etymology_tree(text) == "Inherited from Old East Slavic х."
    # a compound's diagram has several Russian lines; the last one ends it
    compound = "Etymology tree\nRussian с- (s-)\nRussian спутник\nFrom с- (s-) + пу́тник (pútnik)."
    assert strip_etymology_tree(compound) == "From с- (s-) + пу́тник (pútnik)."


def test_strip_etymology_tree_keeps_text_around_the_diagram() -> None:
    text = "PIE word\n *h₁en\nEtymology tree\nRussian в\nInherited from Old East Slavic въ (vŭ)."
    assert strip_etymology_tree(text) == "PIE word\n *h₁en\nInherited from Old East Slavic въ (vŭ)."


def test_strip_etymology_tree_leaves_unclear_text_unchanged() -> None:
    plain = "Inherited from Proto-Slavic *dělati (“to do”)."
    assert strip_etymology_tree(plain) == plain
    # prose glued to the last diagram line: no clean boundary, so no cut
    glued = "Etymology tree\nLatin catholicusbor.\nRussian католик Borrowed from German Katholik."
    assert strip_etymology_tree(glued) == glued
    # the words "Etymology tree" inside a sentence are not the diagram
    inline = "See the Etymology tree on the page."
    assert strip_etymology_tree(inline) == inline


def test_cognates_only_en_fr_de(entries: list[Entry]) -> None:
    (pyat,) = find(entries, "пять")
    assert {(c.lang, c.term) for c in pyat.cognates} == {
        ("en", "five"),
        ("de", "fünf"),
        ("fr", "cinq"),
    }
    # стать (noun) lists Ukrainian, English and Ancient Greek: only English is kept.
    (stat_noun,) = find(entries, "стать", "noun")
    assert stat_noun.cognates == (Cognate("en", "stead"),)
    # замок's cognates are Middle High German / Old East Slavic / Russian: none kept.
    assert all(e.cognates == () for e in find(entries, "замок"))


def test_pie_forms_from_root_template(entries: list[Entry]) -> None:
    assert find(entries, "идти")[0].pie_forms == (PieForm("*h₁ey-", "root"),)
    assert find(entries, "стать", "verb")[0].pie_forms == (PieForm("*steh₂-", "root"),)
    assert find(entries, "пять")[0].pie_forms == (PieForm("*penkʷ-", "root"),)
    assert find(entries, "делать")[0].pie_forms == ()


def test_znat_has_pie_root_and_chain_form_and_pie_ancestor(entries: list[Entry]) -> None:
    verb = find(entries, "знать", "verb")[0]
    assert verb.pie_forms == (PieForm("*ǵneh₃-", "root"), PieForm("*ǵnéh₃t", "chain"))
    assert verb.ancestor == Ancestor("ine-pro", "*ǵnéh₃t")
    assert {c.lang: c.term for c in verb.cognates} == {"en": "know", "de": "kennen"}


def test_ancestor_is_oldest_stage_not_last_listed(entries: list[Entry]) -> None:
    # идти lists orv ити, sla-pro *jьti, then a side note sla-pro *šьdlъ: first sla-pro wins.
    assert find(entries, "идти")[0].ancestor == Ancestor("sla-pro", "*jьti")
    assert find(entries, "делать")[0].ancestor == Ancestor("sla-pro", "*dělati")
    assert find(entries, "сталь")[0].ancestor == Ancestor("de", "Stahl")


def test_nothing_is_invented_without_etymology_templates(entries: list[Entry]) -> None:
    for entry in entries:
        if not entry.etymology_text:
            assert entry.cognates == ()
            assert entry.pie_forms == ()
            assert entry.ancestor is None


def raw_entry(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "word": "тест",
        "lang_code": "ru",
        "pos": "noun",
        "senses": [{"glosses": ["a test"]}],
    }
    return base | overrides


def test_parse_entry_without_etymology_shows_nothing() -> None:
    entry = parse_entry(raw_entry())
    assert entry is not None
    assert entry.etymology_text is None
    assert entry.cognates == ()
    assert entry.pie_forms == ()
    assert entry.ancestor is None


def test_parse_entry_ignores_old_stages_and_other_languages_and_empty_terms() -> None:
    templates = [
        {"name": "cog", "args": {"1": "ang", "2": "stede"}},
        {"name": "cog", "args": {"1": "gmh", "2": "sloȥ"}},
        {"name": "cog", "args": {"1": "uk", "2": "стать"}},
        {"name": "cog", "args": {"1": "en", "2": ""}},
        {"name": "cog", "args": {"1": "en", "2": "-"}},
        {"name": "noncog", "args": {"1": "en", "2": "nope"}},
        {"name": "cog", "args": {"1": "en", "2": "stead", "t": "place"}},
        {"name": "cog", "args": {"1": "en", "2": "stead"}},  # duplicate
        {"name": "cog", "args": {"1": "de", "2": "Stadt", "3": "Städte", "4": "city", "tr": "x"}},
    ]
    entry = parse_entry(raw_entry(etymology_text="text", etymology_templates=templates))
    assert entry is not None
    assert entry.cognates == (
        Cognate("en", "stead", gloss="place"),
        Cognate("de", "Stadt", alt="Städte", transliteration="x", gloss="city"),
    )


def test_parse_entry_pie_forms_and_ancestor_rules() -> None:
    templates = [
        {"name": "root", "args": {"1": "ru", "2": "ar", "3": "ktb"}},
        {"name": "root", "args": {"1": "ru", "2": "ine-pro", "3": "*(s)meh₂-", "4": "*meh₃-"}},
        {"name": "root", "args": {"1": "ru", "2": "ine-pro", "3": "*meh₃-"}},  # duplicate
        {"name": "inh", "args": {"1": "ru", "2": "sla-pro", "3": "*x"}},
        {"name": "der", "args": {"1": "ru", "2": "ine-pro", "3": "*ancestor"}},
        {"name": "inh+", "args": {"1": "ru", "2": "ine-pro", "3": "*ancestor"}},  # duplicate
        {"name": "cog", "args": {"1": "ru", "2": "ine-pro", "3": "*not-a-chain"}},
        {"name": "inh", "args": {"1": "uk", "2": "ine-pro", "3": "*other-word"}},
    ]
    entry = parse_entry(raw_entry(etymology_text="text", etymology_templates=templates))
    assert entry is not None
    assert entry.pie_forms == (
        PieForm("*(s)meh₂-", "root"),
        PieForm("*meh₃-", "root"),
        PieForm("*ancestor", "chain"),
    )
    assert entry.ancestor == Ancestor("ine-pro", "*ancestor")


def test_parse_entry_ignores_templates_without_etymology_text() -> None:
    templates = [
        {"name": "cog", "args": {"1": "en", "2": "know"}},
        {"name": "root", "args": {"1": "ru", "2": "ine-pro", "3": "*r-"}},
        {"name": "inh", "args": {"1": "ru", "2": "sla-pro", "3": "*x"}},
    ]
    entry = parse_entry(raw_entry(etymology_templates=templates))
    assert entry is not None
    assert (entry.cognates, entry.pie_forms, entry.ancestor) == ((), (), None)


def test_parse_entry_rejects_other_languages_and_form_of() -> None:
    assert parse_entry(raw_entry(lang_code="uk")) is None
    only_form_of = [{"glosses": ["plural of тест"], "tags": ["form-of"]}]
    assert parse_entry(raw_entry(senses=only_form_of)) is None


def test_parse_entry_keeps_every_gloss_and_skips_form_of_senses() -> None:
    senses: list[dict[str, Any]] = [{"glosses": [f"g{i}"]} for i in range(8)]
    senses.insert(1, {"glosses": ["form"], "tags": ["form-of"]})
    entry = parse_entry(raw_entry(senses=senses))
    assert entry is not None
    assert entry.glosses == tuple(f"g{i}" for i in range(8))
    assert entry.raw_glosses == entry.glosses


def test_raw_glosses_keep_qualifiers(entries: list[Entry]) -> None:
    (verb,) = find(entries, "находить")
    assert verb.glosses[1] == "to think, to consider"
    assert verb.raw_glosses[1] == "(figuratively) to think, to consider"
    (prefix,) = find(entries, "на-")
    assert prefix.raw_glosses[0] == "(with verbs) onto, upon"


def test_raw_gloss_trailing_colon_is_trimmed() -> None:
    senses = [{"glosses": ["world"], "raw_glosses": ["(poetic) world:"]}]
    entry = parse_entry(raw_entry(senses=senses))
    assert entry is not None
    assert entry.raw_glosses == ("(poetic) world",)


def test_present_forms_of_imperfective_verb(entries: list[Entry]) -> None:
    (verb,) = find(entries, "находить")
    assert verb.present_forms == PresentForms("нахожу́", "нахо́дишь", "нахо́дят")
    (pf,) = find(entries, "найти")
    assert pf.present_forms is None  # perfective forms are tagged future
    assert find(entries, "замок", "noun")[0].present_forms is None


def test_components_from_affix_templates(entries: list[Entry]) -> None:
    assert find(entries, "находить")[0].components == ("на-", "ходи́ть")
    assert find(entries, "найти")[0].components == ("на-", "-йти́")  # {{surf}}
    assert find(entries, "знать", "verb")[0].components == ()


def test_components_from_old_style_templates_and_other_languages() -> None:
    def parts(*templates: dict[str, Any]) -> tuple[str, ...]:
        entry = parse_entry(
            raw_entry(etymology_text="From parts.", etymology_templates=list(templates))
        )
        assert entry is not None
        return entry.components

    assert parts({"name": "prefix", "args": {"1": "ru", "2": "на", "3": "ходить"}}) == (
        "на-",
        "ходить",
    )
    assert parts({"name": "suffix", "args": {"1": "ru", "2": "добрый", "3": "ость"}}) == (
        "добрый",
        "-ость",
    )
    assert parts({"name": "af", "args": {"1": "ru", "2": "на-<t:on>", "3": "ходить"}}) == (
        "на-",
        "ходить",
    )
    # знак's {{af}} is Proto-Slavic, not Russian.
    assert parts({"name": "af", "args": {"1": "sla-pro", "2": "*znati", "3": "*-kъ"}}) == ()


def test_chain_in_order_first_per_language(entries: list[Entry]) -> None:
    verb = find(entries, "знать", "verb")[0]
    assert verb.chain == (
        ChainLink("orv", "знати"),
        ChainLink("sla-pro", "*znati"),
        ChainLink("ine-bsl-pro", "*źnōˀtei"),
        ChainLink("ine-pro", "*ǵnéh₃t"),
    )
    (idti,) = find(entries, "идти")
    assert idti.chain == (ChainLink("orv", "ити"), ChainLink("sla-pro", "*jьti"))  # no *šьdlъ


def test_examples_need_type_example_and_translation(entries: list[Entry]) -> None:
    (verb,) = find(entries, "находить")
    assert verb.examples == (
        Example("Временами на меня находит вдохновение", "Sometimes I find inspiration."),
    )
    senses = [
        {
            "glosses": ["g"],
            "examples": [
                {"text": "no translation here", "type": "example"},
                {"text": "a quotation", "type": "quotation", "translation": "q"},
                {"text": "keep me", "type": "example", "english": "kept"},
            ],
        }
    ]
    entry = parse_entry(raw_entry(senses=senses))
    assert entry is not None
    assert entry.examples == (Example("keep me", "kept"),)


def test_build_db_writes_all_tables(tmp_path: Path) -> None:
    out = tmp_path / "ru.sqlite"
    assert build_db(FIXTURE, out) == 19
    assert not out.with_name("ru.sqlite.tmp").exists()
    with sqlite3.connect(out) as con:
        assert con.execute("SELECT COUNT(*) FROM entry").fetchone() == (19,)
        assert con.execute(
            "SELECT p.first_sg, p.second_sg, p.third_pl FROM present_forms p "
            "JOIN entry e ON e.id = p.entry_id WHERE e.word = 'находить'"
        ).fetchall() == [("нахожу́", "нахо́дишь", "нахо́дят")]
        assert con.execute(
            "SELECT part FROM etymology_component c JOIN entry e ON e.id = c.entry_id "
            "WHERE e.word = 'находить' ORDER BY ord"
        ).fetchall() == [("на-",), ("ходи́ть",)]
        assert con.execute(
            "SELECT COUNT(*) FROM entry e WHERE NOT EXISTS "
            "(SELECT 1 FROM sense s WHERE s.entry_id = e.id)"
        ).fetchone() == (0,)
        assert con.execute(
            "SELECT lang, term FROM etymology_cognate c JOIN entry e ON e.id = c.entry_id "
            "WHERE e.word = 'пять' AND c.lang = 'fr'"
        ).fetchall() == [("fr", "cinq")]
        assert con.execute(
            "SELECT form, kind FROM pie_form r JOIN entry e ON e.id = r.entry_id "
            "WHERE e.word = 'знать' AND e.pos = 'verb' ORDER BY ord"
        ).fetchall() == [("*ǵneh₃-", "root"), ("*ǵnéh₃t", "chain")]
        assert con.execute(
            "SELECT ancestor_lang, ancestor_term FROM entry WHERE word = 'знать' AND pos = 'verb'"
        ).fetchall() == [("ine-pro", "*ǵnéh₃t")]
        assert con.execute(
            "SELECT lookup_key FROM entry WHERE word = 'замок' AND etymology_number = 1"
        ).fetchall() == [("замок",)]
    con.close()


def test_failed_build_keeps_existing_db(tmp_path: Path) -> None:
    out = tmp_path / "ru.sqlite"
    build_db(FIXTURE, out)
    before = out.read_bytes()
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n", encoding="utf-8")
    with pytest.raises(ValueError):
        build_db(bad, out)
    assert out.read_bytes() == before
    assert not out.with_name("ru.sqlite.tmp").exists()


def test_pronunciations_skip_regional_and_dated(entries: list[Entry]) -> None:
    assert [e.ipa for e in find(entries, "замок")] == [("[ˈzamək]",), ("[zɐˈmok]",)]
    assert find(entries, "делать")[0].ipa == ("[ˈdʲeɫətʲ]",)  # not the Belarus/Ukraine ones
    assert find(entries, "найти")[0].ipa == ("[nɐjˈtʲi]", "[nɐjˈtʲːi]")
