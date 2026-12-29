from itertools import product
from string import ascii_lowercase

import pytest

from minos.domain.reference import QueryTimeoutError
from minos.domain.search import Correction
from minos.store.query_budget import QueryBudget
from minos.store.word_index import Ranking, Slot, WordIndex


def ranked(names: tuple[str, ...], *tokens: str) -> Ranking:
    index = WordIndex.build([(name, 1.0) for name in names], {})
    return index.rank(tokens, [(token,) for token in tokens], limit=10)


def test_a_partial_match_ranks_after_the_names_that_match_every_word() -> None:
    result = ranked(
        ("kolonoskopia", "kolonoskopia z biopsją", "biopsja wątroby"),
        "kolonoskopia",
        "biopsją",
    )
    assert [(hit.position, hit.matched) for hit in result.hits] == [
        (1, 2),
        (0, 1),
        (2, 1),
    ]


def test_a_word_inside_a_longer_source_word_is_found_and_labelled() -> None:
    result = ranked(("fiberokolonoskopia", "gastroskopia"), "kolonoskopia")
    assert [(hit.position, hit.kind) for hit in result.hits] == [(0, "inner")]


def test_a_misspelling_is_corrected_and_the_correction_is_reported() -> None:
    result = ranked(("kolonoskopia",), "kolanoskopia")
    assert [(hit.position, hit.kind) for hit in result.hits] == [(0, "corrected")]
    assert result.corrections == (Correction("kolanoskopia", "kolonoskopia"),)


def test_names_tied_past_the_limit_keep_source_order() -> None:
    result = ranked(("wariant",) * 15, "wariant")
    assert [hit.position for hit in result.hits] == list(range(10))


def test_the_limit_keeps_the_best_names_wherever_they_stand() -> None:
    fillers = letters(14, 4)
    names = tuple(
        " ".join(("wariant", *fillers[: 14 - position])) for position in range(15)
    )
    result = ranked(names, "wariant")
    assert [hit.position for hit in result.hits] == list(range(14, 4, -1))


def plain(token: str) -> Slot:
    return Slot(token, ((token, (token,), 1.0),), True)


TONSIL = Slot(
    "tonsilektomia",
    (("tonsilektomia", (), 1.0), ("migdałek", ("migdałek",), 0.9)),
    False,
)


@pytest.mark.parametrize(
    ("name", "slots", "kind"),
    [
        ("biopsja bursztynowy", (plain("biopsja"), plain("bursztyn")), "form"),
        ("bursztynowy żółć", (plain("bursztyn"), plain("zolc")), "folded"),
        ("żółć żył", (plain("zolc"), plain("żyła")), "stem"),
        ("żył fiberokolonoskopia", (plain("żyła"), plain("kolonoskopia")), "inner"),
        ("fiberokolonoskopia migdałków", (plain("kolonoskopia"), TONSIL), "expanded"),
        ("migdałków kolonoskopia", (TONSIL, plain("kolanoskopia")), "corrected"),
    ],
)
def test_a_name_two_kinds_of_word_reach_reports_the_weaker_kind(
    name: str, slots: tuple[Slot, ...], kind: str
) -> None:
    index = WordIndex.build([(name, 1.0)], {"migdałków": ["migdałek"]})
    result = index.rank_slots(slots, tuple(slot.token for slot in slots), limit=10)
    assert [hit.kind for hit in result.hits] == [kind]


def test_a_name_an_exact_and_a_corrected_word_reach_reports_the_correction() -> None:
    result = ranked(("kolonoskopia biopsja",), "biopsja", "kolanoskopia")
    assert [(hit.position, hit.matched, hit.kind) for hit in result.hits] == [
        (0, 2, "corrected")
    ]


def test_a_word_beginning_is_completed_without_a_correction() -> None:
    result = ranked(("bursztynowy",), "bursztyn")
    assert [(hit.position, hit.kind) for hit in result.hits] == [(0, "form")]
    assert result.corrections == ()


def test_only_bare_input_is_folded_and_a_typed_diacritic_is_a_correction() -> None:
    bare = ranked(("żółć",), "zolc")
    typed = ranked(("testowy",), "tęstowy")
    assert [hit.kind for hit in bare.hits] == ["folded"]
    assert bare.corrections == ()
    assert [hit.kind for hit in typed.hits] == ["corrected"]
    assert typed.corrections == (Correction("tęstowy", "testowy"),)


def test_a_negated_word_never_finds_a_name_without_the_negation() -> None:
    result = ranked(("powikłania", "wariant bez powikłań"), "bez", "powikłań")
    assert [hit.position for hit in result.hits] == [1]


def test_with_never_finds_without_and_numbers_never_change() -> None:
    qualified = ranked(
        ("wariant bez powikłań", "wariant"), "wariant", "z", "powikłaniami"
    )
    numbered = ranked(("cukrzyca typu 2", "cukrzyca"), "cukrzyca", "typu", "9")
    assert [hit.position for hit in qualified.hits] == [1]
    assert [hit.position for hit in numbered.hits] == [1]


@pytest.mark.parametrize("typed", ["z", "bez"])
def test_a_name_holding_with_and_without_is_found_by_either(typed: str) -> None:
    result = ranked(("zabieg z implantem bez powikłań",), "zabieg", typed)
    assert [(hit.position, hit.matched) for hit in result.hits] == [(0, 2)]


@pytest.mark.parametrize("typed", ["2", "3"])
def test_a_name_holding_two_numbers_is_found_by_either(typed: str) -> None:
    result = ranked(("zabieg 2 i 3",), "zabieg", typed)
    assert [(hit.position, hit.matched) for hit in result.hits] == [(0, 2)]


def test_literal_words_alone_never_make_a_partial_match() -> None:
    assert ranked(("bez", "nie"), "bez").hits == ()


def test_a_word_any_index_knows_is_never_corrected() -> None:
    index = WordIndex.build([("karta", 1.0)], {})
    result = index.rank(("kxrta",), [("kxrta",)], limit=10, fixed=frozenset({"kxrta"}))
    assert result.corrections == ()
    assert result.hits == ()


def test_four_letters_are_never_corrected_and_five_take_one_edit() -> None:
    assert ranked(("abce",), "abcd").corrections == ()
    assert ranked(("karta",), "kxrta").corrections == (Correction("kxrta", "karta"),)


def test_seven_letters_take_one_edit_and_eight_take_two() -> None:
    assert ranked(("abcdefg",), "abxdexg").corrections == ()
    assert ranked(("abcdefgh",), "abxdefxh").corrections == (
        Correction("abxdefxh", "abcdefgh"),
    )


def test_two_equally_close_words_are_no_correction() -> None:
    result = ranked(("karta", "kurta"), "kxrta")
    assert result.corrections == ()
    assert result.hits == ()


def test_a_correction_never_swaps_one_operation_ending_for_another() -> None:
    assert ranked(("xyzotomia",), "xyzektomia").corrections == ()
    assert ranked(("xyzektomia",), "xyzektomie").corrections == (
        Correction("xyzektomie", "xyzektomia"),
    )


def test_a_compound_the_word_formation_table_reads_is_no_misspelling() -> None:
    assert ranked(("tonsilotomia",), "tonsilektomia").corrections == ()


def test_an_expansion_slot_reaches_the_polish_words_it_stands_for() -> None:
    index = WordIndex.build(
        [("wycięcie migdałków", 1.0), ("wycięcie nerki", 1.0)],
        {"migdałków": ["migdałek"]},
    )
    result = index.rank_slots(
        (
            Slot(
                "tonsilektomia",
                (
                    ("tonsilektomia", (), 1.0),
                    ("migdałek", ("migdałek",), 0.9),
                ),
                False,
            ),
            Slot("tonsilektomia", (("wycięcie", ("wycięcie",), 0.9),), False),
        ),
        ("tonsilektomia",),
        limit=10,
    )
    assert [(hit.position, hit.matched, hit.kind) for hit in result.hits] == [
        (0, 2, "expanded"),
        (1, 1, "expanded"),
    ]


def test_a_genitive_plural_that_drops_the_ending_is_reached() -> None:
    result = ranked(("wycięcie żył",), "żyła")
    assert [hit.kind for hit in result.hits] == ["stem"]


def ranked_late(words: list[str], token: str) -> Ranking:
    index = WordIndex.build([(word, 1.0) for word in words], {})
    return index.rank((token,), [(token,)], limit=10, budget=QueryBudget(seconds=-1.0))


def letters(count: int, size: int) -> list[str]:
    return ["".join(item) for item in product(ascii_lowercase, repeat=size)][:count]


def test_a_ranking_past_its_deadline_stops_while_scoring_postings() -> None:
    name = " ".join(["wariant", *("wariant" + letter for letter in "abcdefghijklmn")])
    with pytest.raises(QueryTimeoutError):
        _ = ranked_late([name] * 20, "wariant")


def test_a_word_beginning_scan_past_its_deadline_stops() -> None:
    words = ["kardixq" + item + "aaaaaaa" for item in letters(300, 2)]
    with pytest.raises(QueryTimeoutError):
        _ = ranked_late(words, "kardixyzw")


def test_an_inner_word_scan_past_its_deadline_stops() -> None:
    words = [item + "kardixyzw" * 6 for item in letters(15, 2)]
    with pytest.raises(QueryTimeoutError):
        _ = ranked_late(words, "kardixyzw")


def test_a_misspelling_search_past_its_deadline_stops() -> None:
    words = ["w" + item for item in letters(8200, 3)]
    with pytest.raises(QueryTimeoutError):
        _ = ranked_late(words, "qqqqqq")


def test_each_ranking_phase_checks_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checks: list[QueryBudget] = []

    def counted(budget: QueryBudget) -> None:
        checks.append(budget)

    monkeypatch.setattr(QueryBudget, "check", counted)
    index = WordIndex.build([("wariant", 1.0)] * 300, {})
    _ = index.rank(("wariant",), [("wariant",)], limit=10, budget=QueryBudget())
    # Why: 300 postings, 300 reached and 300 scored names each pass 256 steps once.
    assert len(checks) == 3


def ending(token: str, *, inflectable: bool = True) -> Slot:
    return Slot(token, ((token, (token,), 1.0),), False, inflectable)


@pytest.mark.parametrize(
    ("name", "slots", "kind"),
    [
        ("wagotomia", (ending("wagotomii"),), "inflected"),
        ("wagotomia", (ending("wagotomii", inflectable=False),), "stem"),
        ("endograft", (ending("endograftem"),), "inflected"),
        ("zatorowość", (ending("zatorowosci"),), "bare_inflected"),
        ("zatorowość", (ending("zatorowosci", inflectable=False),), "stem"),
        ("koloru", (ending("kolono"),), "stem"),
        ("wagotomia koloru", (ending("wagotomii"), ending("kolono")), "stem"),
        ("wagotomia żółć", (ending("wagotomii"), ending("zolc")), "inflected"),
        (
            "wagotomia zatorowość",
            (ending("wagotomii"), ending("zatorowosci")),
            "bare_inflected",
        ),
        (
            "koloru zatorowość",
            (ending("kolono"), ending("zatorowosci")),
            "stem",
        ),
    ],
)
def test_another_case_of_a_word_is_told_from_a_similar_word(
    name: str, slots: tuple[Slot, ...], kind: str
) -> None:
    index = WordIndex.build([(name, 1.0)], {})
    result = index.rank_slots(slots, tuple(slot.token for slot in slots), limit=10)
    assert [hit.kind for hit in result.hits] == [kind]


@pytest.mark.parametrize(
    ("name", "token"),
    [("alloprzeszczep", "alloprzeszczepy"), ("alloprzeszczepy", "alloprzeszczepow")],
)
def test_another_case_of_a_word_may_still_be_corrected(name: str, token: str) -> None:
    slot = Slot(token, ((token, (token,), 1.0),), True, True)
    result = WordIndex.build([(name, 1.0)], {}).rank_slots((slot,), (token,), limit=10)
    assert result.corrections == (Correction(token, name),)
