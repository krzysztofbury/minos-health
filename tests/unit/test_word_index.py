from minos.domain.search import Correction
from minos.store.word_index import Ranking, WordIndex


def ranked(names: tuple[str, ...], *tokens: str) -> Ranking:
    index = WordIndex([(name, 1.0) for name in names], {})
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
    result = ranked(("appendektomia",), "apendektomia")
    assert [(hit.position, hit.kind) for hit in result.hits] == [(0, "corrected")]
    assert result.corrections == (Correction("apendektomia", "appendektomia"),)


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


def test_literal_words_alone_never_make_a_partial_match() -> None:
    assert ranked(("bez", "nie"), "bez").hits == ()
