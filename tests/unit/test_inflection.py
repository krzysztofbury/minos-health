import pytest

from minos.domain.inflection import same_bare_declension, same_declension


@pytest.mark.parametrize(
    ("typed", "word"),
    [
        ("wagotomii", "wagotomia"),
        ("walwuloplastyki", "walwuloplastyka"),
        ("walwuloplastyce", "walwuloplastyka"),
        ("walwuloplastyką", "walwuloplastyk"),
        ("podtwardówkowego", "podtwardówkowej"),
        ("podtwardówkowymi", "podtwardówkowa"),
        ("alloprzeszczepów", "alloprzeszczep"),
        ("alloprzeszczepowi", "alloprzeszczepach"),
        ("rozruszniczek", "rozruszniczka"),
        ("rozruszniczkiem", "rozruszniczek"),
        ("resorbowalności", "resorbowalność"),
        ("endografcie", "endograft"),
        ("wankomycyną", "wankomycyna"),
        ("dializatorze", "dializator"),
        ("aferezie", "afereza"),
        ("stymuloda", "stymulodzie"),
        ("katetrologa", "katetrolodze"),
        ("neurotubuła", "neurotubule"),
        ("stenta", "stentem"),
        ("krwią", "krwi"),
        ("niemowlęciu", "niemowląt"),
        ("niemowlętom", "niemowlę"),
    ],
)
def test_two_cases_of_one_word_share_a_declension(typed: str, word: str) -> None:
    assert same_declension(typed, word)
    assert same_declension(word, typed)


@pytest.mark.parametrize(
    ("typed", "word"),
    [
        ("kolono", "koloru"),
        ("prostate", "prosta"),
        ("elektrokardiografii", "elektrokardiogram"),
        ("kolonoskopii", "kolonoskopowa"),
        ("katetrami", "katetrej"),
        ("iiia", "iii"),
        ("guza", "guzem"),
        ("wagotomii", "wagotonii"),
        ("", "stent"),
        ("", ""),
    ],
)
def test_words_that_only_begin_alike_share_none(typed: str, word: str) -> None:
    assert not same_declension(typed, word)
    assert not same_declension(word, typed)


@pytest.mark.parametrize(
    ("typed", "word"),
    [
        ("zatorowosci", "zatorowość"),
        ("elektrowstrzasowej", "elektrowstrząsowa"),
        ("resorbowalnoscia", "resorbowalności"),
        ("alloprzeszczepow", "alloprzeszczep"),
        ("neurotubule", "neurotubuła"),
        ("krwia", "krwi"),
        ("niemowletom", "niemowląt"),
    ],
)
def test_a_case_typed_without_polish_letters_shares_the_declension(
    typed: str, word: str
) -> None:
    assert same_bare_declension(typed, word)


@pytest.mark.parametrize(
    ("typed", "word"),
    [
        ("zatorowóść", "zatorowość"),
        ("elektrowstrząsowej", "elektrowstrzasowa"),
        ("zoladkami", "żołądkowy"),
        ("prostate", "prostą"),
    ],
)
def test_a_typed_polish_letter_or_another_ending_still_counts(
    typed: str, word: str
) -> None:
    assert not same_bare_declension(typed, word)
