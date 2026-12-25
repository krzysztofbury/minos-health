import pytest

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ArtifactError
from minos.domain.search import Correction, prepare_query
from minos.store import name_vocabulary
from minos.store.known_words import KnownWords
from minos.store.name_dictionary import name_query, spelling_answer
from minos.store.name_vocabulary import vocabulary
from minos.store.word_index import WordIndex


def forms(word: str) -> list[str] | None:
    parts = vocabulary().segment(word)
    return None if parts is None else [part.form for part in parts]


def test_a_compound_splits_into_its_pinned_forms_in_any_case() -> None:
    assert forms("tonsilektomia") == ["tonsil", "ektomia"]
    assert forms("tonsilektomii") == ["tonsil", "ektomia"]
    assert forms("ezofagogastroduodenoskopia") == [
        "ezofag",
        "gastro",
        "duodeno",
        "skopia",
    ]


def test_a_word_without_an_operation_ending_is_not_split() -> None:
    assert forms("laparoskopowa") is None
    assert forms("strona") is None
    assert vocabulary().final_of("kolostomia") == "stomia"
    assert vocabulary().final_of("kolektomia") == "ektomia"


def test_a_glossary_term_of_several_words_is_read_whole() -> None:
    found = vocabulary().glossary(("tur", "p", "prostaty"), 0)
    assert found is not None
    size, meaning = found
    assert size == 2
    assert meaning.source == "glossary"
    assert meaning.status == "proposed"


def test_a_table_that_differs_from_its_pinned_digest_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vocabulary.cache_clear()
    monkeypatch.setattr(name_vocabulary, "GLOSSARY_SHA256", "0" * 64)
    with pytest.raises(ArtifactError):
        _ = vocabulary()
    monkeypatch.undo()
    vocabulary.cache_clear()
    assert vocabulary().terms


def test_an_unknown_compound_is_searched_by_its_pieces_and_reported() -> None:
    index = WordIndex.build([("wycięcie migdałków podniebiennych", 1.0)], {})
    query = name_query(
        ("tonsilektomia",), PolishMorphology(), (index,), KnownWords.of(())
    )
    assert [slot.token for slot in query.slots] == ["tonsilektomia"] * 2
    assert query.expansions == (
        Correction(
            "tonsilektomia",
            "migdałek podniebienny wycięcie usunięcie resekcja",
            "word_formation",
            "proposed",
        ),
    )


def test_a_term_an_index_spells_is_widened_in_place_and_kept() -> None:
    index = WordIndex.build([("usunięcie torbieli", 1.0)], {})
    query = name_query(
        ("usunięcie", "torbieli"), PolishMorphology(), (index,), KnownWords.of(())
    )
    assert len(query.slots) == 2
    first = query.expansions[0]
    assert (first.typed, first.source, first.kept) == ("usunięcie", "glossary", True)
    shown = spelling_answer(prepare_query("usunięcie torbieli"), query.expansions)
    assert shown is not None
    assert str(shown["query"]).startswith("usunięcie (wycięcie")
