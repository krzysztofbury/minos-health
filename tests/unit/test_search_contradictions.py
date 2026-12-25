import sqlite3
from typing import Literal

from minos.domain.search import SearchRequest, prepare_query
from minos.store.search_synonyms import contradicting_wordings


def connection() -> sqlite3.Connection:
    database = sqlite3.connect(":memory:")
    _ = database.executescript(
        """CREATE TABLE search_synonym (id, system, term, source_wording, entry_json);
        INSERT INTO search_synonym VALUES
          ('t1', 'icd10-pl', 'cukrzyca typu 1', 'cukrzyca insulinozależna', '{}'),
          ('t2', 'icd10-pl', 'cukrzyca typu 2', 'cukrzyca insulinoniezależna', '{}'),
          ('p', 'icd10-pl', 'pochp', 'przewlekła obturacyjna choroba płuc', '{}');"""
    )
    return database


def wordings(
    query: str, language: Literal["en", "pl"] = "pl"
) -> tuple[tuple[frozenset[str], frozenset[str]], ...]:
    return contradicting_wordings(
        connection(),
        SearchRequest("icd10-pl", prepare_query(query), "r", language=language),
    )


def test_a_typed_number_rules_out_its_sibling_synonyms_wording() -> None:
    assert wordings("cukrzyca typu 2 ze śpiączką") == (
        (
            frozenset({"cukrzyca", "insulinozależna"}),
            frozenset({"cukrzyca", "insulinoniezależna"}),
        ),
    )


def test_an_english_search_ignores_polish_synonyms() -> None:
    assert wordings("cukrzyca typu 2", "en") == ()


def test_a_query_without_a_numbered_synonym_rules_nothing_out() -> None:
    assert wordings("cukrzyca ze śpiączką") == ()
    assert wordings("pochp zaostrzenie") == ()
