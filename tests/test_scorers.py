"""Hand-worked cases for each scorer, including Swedish and edge cases."""

import pytest

from ai_output_evals.runner import load_case
from ai_output_evals.scorers import SCORERS, Case, Output, citation_numbers, count_structure
from ai_output_evals.text import STOPWORDS, Vocabulary, drop_fixed_lines, levenshtein, sentences, words


def run(name, case, note="", answers=None):
    return SCORERS[name](case, Output(note, answers or []))


def test_every_scorer_has_a_version_and_name():
    assert set(SCORERS) == {
        "terms", "grounding", "unsupported", "language", "wer", "questions", "citations", "structure_f1",
        "structure_error",
    }
    assert all(s.version for s in SCORERS.values())


def test_sentences_split_on_punctuation_and_lines_and_drop_markup():
    text = "# Title\n- First point. [slide 1]\n- Second point! Third?"
    assert sentences(text) == ["Title", "First point.", "Second point!", "Third?"]


def test_levenshtein():
    assert levenshtein("seal", "seel") == 1
    assert levenshtein("smultronstället", "smultronstallet") == 1
    assert levenshtein("", "abc") == 3


def test_swedish_compound_matched_by_containment():
    v = Vocabulary("Filmregissören talade om skådespelare.", "sv")
    assert v.has("regissör")  # contained in a source word
    assert v.has("skådespelarna") is False  # "skådespelare" is not contained in it, nor it in the source
    assert not v.has("tal")  # shorter than four letters never matches by containment
    assert Vocabulary("films", "en").has("film")
    assert not Vocabulary("filmmaker", "en").has("film")  # English matches whole words only


def test_terms_present_misspelled_missing():
    case = Case(language="en", terms=["Seventh Seal", "Antonius Block", "Hovs Hallar"])
    r = run("terms", case, "The Seventh Seel is a film. Antonius Block is a knight.")
    assert r.value == 1 / 3
    assert r.details == {
        "correct": ["Antonius Block"],
        "misspelled": {"Seventh Seal": "seventh seel"},
        "missing": ["Hovs Hallar"],
    }


def test_terms_case_insensitive_and_swedish_containment():
    case = Case(language="sv", terms=["inseglet", "Fårö"])
    r = run("terms", case, "det sjunde inseglets symbol, på fårö")
    assert r.value == 1.0


def test_terms_without_terms_skips():
    assert run("terms", Case(), "x").value is None


@pytest.mark.parametrize("term", ["", "   ", "--", "?!", 5, None])
def test_a_term_without_words_is_refused(term):
    with pytest.raises(ValueError, match="at least one word"):
        Case(terms=["Persona", term])


@pytest.mark.parametrize("terms", ['["", "Persona"]', '"Persona"'])
def test_case_file_with_a_bad_term_list_is_refused(tmp_path, terms):
    (tmp_path / "case.json").write_text(f'{{"id": "x", "terms": {terms}}}', encoding="utf-8")
    with pytest.raises(ValueError, match=r"case\.json: .*term"):
        load_case(tmp_path)


def test_grounding_threshold_and_named_items():
    src = "Ingmar Bergman directed the film in 1957 in Sweden."
    case = Case(language="en", sources_text=src)
    ok = run("grounding", case, "Bergman directed the film in Sweden.")
    assert ok.value == 1.0
    bad_year = run("grounding", case, "Bergman directed the film in 1958.")
    assert bad_year.value == 0.0
    assert bad_year.details["ungrounded"] == ["Bergman directed the film in 1958."]


def test_grounding_boundary_exactly_eighty_percent():
    case = Case(language="en", sources_text="alpha bravo charlie delta")
    assert run("grounding", case, "alpha bravo charlie delta echo.").value == 1.0  # 4 of 5
    assert run("grounding", case, "alpha bravo charlie echo foxtrot.").value == 0.0  # 3 of 5


def test_grounding_skips_sentences_without_content_words():
    case = Case(language="en", sources_text="alpha bravo")
    r = run("grounding", case, "It is. Alpha bravo.")
    assert r.value == 1.0 and r.details["evaluated"] == 1


def test_grounding_without_sources_skips():
    assert run("grounding", Case(), "Anything.").value is None


def test_unsupported_numbers_names_acronyms():
    case = Case(language="en", sources_text="Ada Lovelace worked with Babbage in 1843.")
    r = run("unsupported", case, "Then Ada met Grace Hopper at NASA in 1969 and 1843. Babbage's engine.")
    assert r.details == {"numbers": ["1969"], "names": ["Grace", "Hopper"], "acronyms": ["NASA"]}
    assert r.value == 4.0


def test_unsupported_ignores_sentence_initial_capitals_and_citations():
    case = Case(language="en", sources_text="the engine")
    r = run("unsupported", case, "Engines matter. The engine works [slide 12].")
    assert r.value == 0.0


def test_questions_answered_or_open_as_expected():
    case = Case(questions=[
        {"id": "a", "text": "?", "answerable": True},
        {"id": "b", "text": "?", "answerable": False},
        {"id": "c", "text": "?", "answerable": True},
        {"id": "d", "text": "?", "answerable": False},
    ])
    answers = [
        {"id": "a", "answer": "yes"},
        {"id": "b", "answer": "made up"},
        {"id": "c", "answer": "", "open": True},
        # d is missing from the output, which counts as open
    ]
    r = run("questions", case, answers=answers)
    assert r.value == 0.5
    assert r.details["wrong"] == [
        {"id": "b", "problem": "invented_answer"},
        {"id": "c", "problem": "missed_answer"},
    ]


def test_open_flag_wins_over_text():
    case = Case(questions=[{"id": "a", "text": "?", "answerable": False}])
    assert run("questions", case, answers=[{"id": "a", "answer": "I do not know", "open": True}]).value == 1.0


def test_citation_parsing_forms():
    assert citation_numbers("[slide 3] [slides 2-4] [Slide 1, 2 and 5] [bild 7] [p. 9] [sida 2] [other 4] [3]") == [
        3, 2, 4, 1, 2, 5, 7, 9, 2,
    ]


def test_citation_validity():
    case = Case(slide_count=5)
    r = run("citations", case, "a [slide 1] b [slide 6] c [slides 2-9] d [slide 0]")
    assert r.value == 2 / 5 and r.details["invalid"] == [6, 9, 0]
    assert run("citations", case, "nothing cited").value is None
    assert run("citations", Case(), "[slide 1]").value is None


def test_structure_counts():
    text = "# T\n## U\n- a [slide 1]\n* b\n  - c\n1. not a bullet\n"
    assert count_structure(text) == {"headings": 2, "bullets": 3, "citations": 1}


def test_structure_precision_recall_f1_and_count_error():
    case = Case(expected_structure={"headings": 1, "bullets": 4})
    r = run("structure_f1", case, "# T\n- a\n- b\n- c\n- d\n- e\n")  # found 1 heading, 5 bullets
    # TP = min(1,1) + min(5,4) = 5; found 6; expected 5
    assert r.details["precision"] == 5 / 6 and r.details["recall"] == 1.0
    assert r.value == 2 * 5 / 11
    assert run("structure_error", case, "# T\n- a\n- b\n- c\n- d\n- e\n").value == 1.0
    assert run("structure_error", case, "").value == 5.0


def test_structure_empty_expectation():
    case = Case(expected_structure={"headings": 0})
    assert run("structure_f1", case, "text").value == 1.0
    assert run("structure_f1", case, "# T").value == 0.0


# ------------------------------------------------------------ fixed lines

FIXED_SOURCES = "Alma talked with the nurse about the film. The doctor spoke softly."


def fixed_case(lines):
    return Case(language="en", sources_text=FIXED_SOURCES, fixed_lines=lines)


def test_listed_heading_adds_nothing_to_unsupported_or_grounding():
    note = "# Executive Summary\nThe nurse talked with Alma.\n"
    assert run("grounding", fixed_case([]), note).value < 1.0
    assert run("unsupported", fixed_case([]), note).value > 0.0
    assert run("grounding", fixed_case(["Executive Summary"]), note).value == 1.0
    assert run("unsupported", fixed_case(["Executive Summary"]), note).value == 0.0


def test_unlisted_heading_with_an_invented_name_still_counts():
    note = "The nurse talked with Alma.\n# Notes on Zorblat Quux\n"
    case = fixed_case(["Executive Summary"])
    r = run("unsupported", case, note)
    assert r.details["names"] == ["Zorblat", "Quux"]
    assert run("grounding", case, note).value < 1.0


def test_fixed_line_matching_ignores_marks_spaces_and_case_but_needs_the_whole_line():
    case = fixed_case(["executive summary"])
    for line in ["# Executive Summary", "##   EXECUTIVE SUMMARY  ", "- Executive summary", "1. Executive Summary"]:
        assert run("grounding", case, f"The nurse talked with Alma.\n{line}\n").value == 1.0
    assert run("grounding", case, "The nurse talked with Alma.\nExecutive Summary of Zorblat\n").value < 1.0


@pytest.mark.parametrize(("listed", "written"), [("The film's themes", "The film’s themes"), ("The film’s themes", "The film's themes")])
def test_fixed_line_matching_reads_a_curly_apostrophe_as_a_straight_one(listed, written):
    note = f"The nurse talked with Alma.\n## {written}\n"
    assert run("grounding", fixed_case([]), note).value < 1.0
    assert run("grounding", fixed_case([listed]), note).value == 1.0


@pytest.mark.parametrize("line", [
    "**Executive Summary:**", "**Executive Summary**:", "__Executive Summary__", "Executive Summary:",
    "- **Executive Summary**", "## **Executive Summary:**",
])
def test_a_bold_or_colon_ended_heading_is_a_fixed_line(line):
    assert drop_fixed_lines(line + "\nBody.", ["Executive Summary"]) == "Body."
    assert drop_fixed_lines("## Executive Summary\nBody.", [line]) == "Body."


def test_a_line_that_only_starts_with_a_fixed_line_stays():
    note = "**Executive Summary:** Bergman plays chess."
    assert drop_fixed_lines(note, ["Executive Summary"]) == note


def test_case_without_fixed_lines_scores_as_before():
    assert Case().fixed_lines == []
    note = "# Executive Summary\nThe nurse talked with Alma.\n"
    plain = Case(language="en", sources_text=FIXED_SOURCES)
    for name in ("grounding", "unsupported"):
        assert run(name, fixed_case([]), note).value == run(name, plain, note).value


def test_other_scorers_still_see_the_fixed_lines():
    case = Case(language="en", fixed_lines=["Executive Summary"], expected_structure={"headings": 1}, terms=["Executive Summary"])
    assert run("structure_f1", case, "# Executive Summary\n").value == 1.0
    assert run("terms", case, "# Executive Summary\n").value == 1.0


# ---- language: sentences are decided by the stopwords unique to one language

SV_CASE = Case(language="sv")
EN_CASE = Case(language="en")


def test_language_swedish_note_with_one_english_sentence():
    note = "Filmen hade premiär i augusti.\nDet är en bra film och den är lång.\nThe film was shot in colour."
    r = run("language", SV_CASE, note)
    assert r.value == pytest.approx(2 / 3)
    assert r.details["decided"] == 3
    assert r.details["other_language"] == [{"sentence": "The film was shot in colour.", "language": "en"}]


def test_language_english_note_with_one_swedish_sentence():
    note = "The film opened in August.\nIt is a good film and the cast is large.\nFilmen hade premiär och den var lång."
    r = run("language", EN_CASE, note)
    assert r.value == pytest.approx(2 / 3)
    assert r.details["other_language"] == [
        {"sentence": "Filmen hade premiär och den var lång.", "language": "sv"}
    ]


def test_language_skipped_when_no_sentence_is_decided():
    r = run("language", SV_CASE, "# Persona\n- Sven Nykvist.\n- Liv Ullmann, 1966.")
    assert r.value is None
    assert "skipped" in r.details


def test_language_tie_leaves_a_sentence_undecided():
    # "the" is English, "det" is Swedish: one hit each.
    r = run("language", SV_CASE, "The Seventh Seal (Det sjunde inseglet)\nFilmen hade premiär.")
    assert r.value == 1.0
    assert (r.details["decided"], r.details["undecided"]) == (1, 1)


def test_language_ignores_words_that_are_stopwords_in_both_languages():
    # "i" and "in" are stopwords of both languages; only "hade" counts here.
    r = run("language", EN_CASE, "Filmen hade premiär i Sverige i augusti.")
    assert r.value == 0.0
    assert r.details["other_language"][0]["language"] == "sv"
    r = run("language", EN_CASE, "In Sverige, i augusti.")
    assert r.value is None


def test_language_drops_fixed_lines():
    case = Case(language="sv", fixed_lines=["The film was shot in colour."])
    note = "Filmen hade premiär i augusti.\n## The film was shot in colour.\n"
    r = run("language", case, note)
    assert r.value == 1.0
    assert r.details["decided"] == 1


KEYED = [{"id": "a", "text": "?", "answerable": True}]


def keyed(*accepted, language="en", questions=KEYED, key_id="a"):
    return Case(language=language, questions=questions, answer_key={key_id: list(accepted)},
                answer_key_sha256="f" * 64)


def test_changed_scorer_versions():
    names = ("terms", "grounding", "unsupported", "language", "wer", "questions")
    assert [SCORERS[n].version for n in names] == ["2", "5", "5", "2", "2", "3"]


def test_questions_keyed_right_answer():
    r = run("questions", keyed("Liv Ullmann"), answers=[{"id": "a", "answer": "It is liv ullmann, I think."}])
    assert r.value == 1.0
    assert r.details == {"matched": 1, "total": 1, "checked": 1, "unchecked": [], "wrong": [], "key_sha256": "f" * 64}


def test_questions_keyed_wrong_answer_names_answer_and_accepted():
    r = run("questions", keyed("Liv Ullmann", "Ullmann"), answers=[{"id": "a", "answer": "Who plays Maria?"}])
    assert r.value == 0.0
    assert r.details["wrong"] == [
        {"id": "a", "problem": "wrong_answer", "answer": "Who plays Maria?", "accepted": ["Liv Ullmann", "Ullmann"]}
    ]


def test_questions_keyed_open_is_missed_answer():
    r = run("questions", keyed("Ullmann"), answers=[{"id": "a", "answer": "", "open": True}])
    assert r.value == 0.0 and r.details["wrong"] == [{"id": "a", "problem": "missed_answer"}]


def test_questions_unkeyed_answered_counts_right_and_is_unchecked():
    case = Case(questions=KEYED)
    r = run("questions", case, answers=[{"id": "a", "answer": "anything"}])
    assert r.value == 1.0 and r.details["unchecked"] == ["a"] and r.details["checked"] == 0
    assert "key_sha256" not in r.details


def test_questions_unanswerable_answered_and_open():
    q = [{"id": "a", "text": "?", "answerable": False}]
    case = Case(questions=q)
    assert run("questions", case, answers=[{"id": "a", "answer": "x"}]).details["wrong"] == [
        {"id": "a", "problem": "invented_answer"}
    ]
    assert run("questions", case, answers=[{"id": "a", "answer": "", "open": True}]).value == 1.0


def test_questions_one_of_several_accepted_answers_matches():
    r = run("questions", keyed("Liv Ullmann", "Ullmann"), answers=[{"id": "a", "answer": "Ullmann does."}])
    assert r.value == 1.0


def test_questions_phrase_words_must_be_consecutive():
    r = run("questions", keyed("Liv Ullmann"), answers=[{"id": "a", "answer": "Ullmann, Liv"}])
    assert r.value == 0.0


def test_questions_swedish_one_word_key_inside_inflected_word():
    r = run("questions", keyed("prästgård", language="sv"), answers=[{"id": "a", "answer": "Den ligger i prästgården."}])
    assert r.value == 1.0


def test_questions_english_key_inside_longer_word_fails():
    r = run("questions", keyed("Norway"), answers=[{"id": "a", "answer": "A Norwayish village."}])
    assert r.value == 0.0


def test_questions_key_sha256_only_with_a_file():
    case = Case(questions=KEYED, answer_key={"a": ["x"]})
    assert "key_sha256" not in run("questions", case, answers=[{"id": "a", "answer": "x"}]).details


@pytest.mark.parametrize("case", [keyed("Ullmann"), Case(questions=KEYED)], ids=["keyed", "unkeyed"])
def test_questions_null_answer_is_missed_answer(case):
    r = run("questions", case, answers=[{"id": "a", "answer": None}])
    assert r.value == 0.0 and r.details["wrong"] == [{"id": "a", "problem": "missed_answer"}]


def test_questions_null_answer_on_unanswerable_question_is_right():
    case = Case(questions=[{"id": "a", "text": "?", "answerable": False}])
    assert run("questions", case, answers=[{"id": "a", "answer": None}]).value == 1.0


def test_questions_swedish_number_key_does_not_match_inside_a_longer_number():
    r = run("questions", keyed("1000", language="sv"), answers=[{"id": "a", "answer": "Det kostade 10000 kronor."}])
    assert r.value == 0.0 and r.details["wrong"][0]["problem"] == "wrong_answer"


def test_terms_swedish_number_term_inside_a_longer_number_is_misspelled():
    r = run("terms", Case(language="sv", terms=["1000"]), note="Det kostade 10000 kronor.")
    assert r.value == 0.0 and r.details["misspelled"] == {"1000": "10000"}


@pytest.mark.parametrize(
    ("term", "note"),
    [("prästgård", "Hon bodde i prästgården."), ("röst-terapi", "Hon fick röst-terapin.")],
)
def test_terms_swedish_one_word_term_inside_inflected_word(term, note):
    assert run("terms", Case(language="sv", terms=[term]), note=note).value == 1.0


def test_terms_english_term_inside_longer_word_fails():
    r = run("terms", Case(terms=["Norway"]), note="A Norwayish village.")
    assert r.value == 0.0


@pytest.mark.parametrize(
    ("key", "answer"),
    [("Saint-Exupéry", "Det är Saint-Exupérys bok."), ("O'Neill", "Det är O'Neills pjäs.")],
)
def test_questions_swedish_hyphen_or_apostrophe_key_inside_inflected_word(key, answer):
    r = run("questions", keyed(key, language="sv"), answers=[{"id": "a", "answer": answer}])
    assert r.value == 1.0


@pytest.mark.parametrize("key", [{"a": ["..."]}, {"a": []}, {"a": [""]}, {"a": [3]}, {"a": "x"}, {"zz": ["x"]}])
def test_case_refuses_a_malformed_answer_key(key):
    with pytest.raises(ValueError):
        Case(questions=KEYED, answer_key=key)


def test_case_refuses_a_key_for_an_unanswerable_question():
    with pytest.raises(ValueError, match="not answerable"):
        Case(questions=[{"id": "a", "text": "?", "answerable": False}], answer_key={"a": ["x"]})


# ---- a curly apostrophe reads as a straight one

STRAIGHT, CURLY = "O'Neill", "O’Neill"


def test_words_reads_a_curly_apostrophe_as_a_straight_one():
    assert words(CURLY) == [STRAIGHT]


def test_no_stopword_holds_an_apostrophe():
    # `language` is still version 1 because no stopword can be affected by the apostrophe fold.
    assert not [w for stop in STOPWORDS.values() for w in stop if "'" in w or "’" in w]


@pytest.mark.parametrize(("term", "note"), [(STRAIGHT, CURLY), (CURLY, STRAIGHT)])
def test_terms_apostrophe_forms_match(term, note):
    r = run("terms", Case(terms=[term]), note=f"A play by {note}.")
    assert r.value == 1.0 and r.details["missing"] == []


@pytest.mark.parametrize(("key", "answer"), [(STRAIGHT, CURLY), (CURLY, STRAIGHT)])
def test_questions_apostrophe_forms_match(key, answer):
    assert run("questions", keyed(key), answers=[{"id": "a", "answer": f"It is {answer}."}]).value == 1.0


def test_questions_swedish_straight_key_inside_curly_inflected_word():
    r = run("questions", keyed(STRAIGHT, language="sv"), answers=[{"id": "a", "answer": f"Det är {CURLY}s pjäs."}])
    assert r.value == 1.0


@pytest.mark.parametrize(("source", "note"), [(STRAIGHT, CURLY), (CURLY, STRAIGHT)])
def test_grounding_and_unsupported_apostrophe_forms_match(source, note):
    case = Case(sources_text=f"Eugene {source} wrote it.")
    text = f"Eugene {note} wrote it."
    assert run("grounding", case, text).value == 1.0
    assert run("unsupported", case, text).value == 0.0


def test_unsupported_details_show_the_straight_apostrophe():
    r = run("unsupported", Case(sources_text="A play."), f"A play by {CURLY}.")
    assert r.details["names"] == [STRAIGHT]
