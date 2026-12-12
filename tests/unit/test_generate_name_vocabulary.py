from dataclasses import replace

import pytest

from minos.domain.morphology import PolishMorphology
from minos.store.word_index import WordIndex
from scripts.generate_name_vocabulary import (
    Context,
    Procedure,
    Proposal,
    finished,
    judge,
    local_endpoint,
    normal_term,
    parse,
    prompt,
    proposals,
)

BATCH = (
    Procedure("47.09", "Inne wycięcie wyrostka robaczkowego", ""),
    Procedure("81.51", "Całkowita wymiana stawu biodrowego", "Wymiana stawu"),
)


def test_each_code_gets_its_names_and_a_dash_means_none() -> None:
    text = "47.09: appendektomia; usunięcie wyrostka\n81.51: -\n12.34: obca"
    assert parse(BATCH, text) == {
        "47.09": ["appendektomia", "usunięcie wyrostka"],
        "81.51": [],
    }


def test_a_repeated_code_prefix_is_read_once() -> None:
    assert parse(BATCH, "47.09: 47.09: appendektomia") == {"47.09": ["appendektomia"]}


def test_reading_stops_when_every_code_is_answered_or_one_repeats() -> None:
    assert not finished(BATCH, "47.09: appendektomia\n81.5")
    assert finished(BATCH, "47.09: a\n81.51: b\n")
    assert finished(BATCH, "47.09: a\n47.09: a\n")


def test_a_prompt_lists_each_code_with_its_parent_title() -> None:
    text = prompt(BATCH)
    assert (
        "81.51: Całkowita wymiana stawu biodrowego (nadrzędna: Wymiana stawu)" in text
    )
    assert "47.09: Inne wycięcie wyrostka robaczkowego (nadrzędna: -)" in text


def test_a_term_is_polish_letters_in_at_most_three_words() -> None:
    assert normal_term(" Endoprotezoplastyka-biodra. ") == "endoprotezoplastyka biodra"
    assert normal_term("TURP") == "turp"
    assert normal_term("stent DES 2") is None
    assert normal_term("wymiana (całkowita)") is None
    assert normal_term("balon tnący®") is None
    assert normal_term("wymiana stawu biodrowego całkowita") is None


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11435/v1",
        "http://localhost:8080/v1/",
        "http://192.168.1.20:8000/v1",
        "http://[::1]:9000/v1",
    ],
)
def test_a_loopback_or_private_endpoint_is_accepted(url: str) -> None:
    assert local_endpoint(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url", ["https://api.example.com/v1", "http://8.8.8.8/v1", "http://intranet/v1"]
)
def test_a_public_or_named_endpoint_is_refused(url: str) -> None:
    with pytest.raises(SystemExit):
        _ = local_endpoint(url)


def test_answers_merge_each_term_across_codes_and_mark_abbreviations() -> None:
    answers = {"47.09": ["Appendektomia", "APP"], "47.01": ["appendektomia"]}
    assert proposals(answers) == [
        Proposal("app", frozenset({"47.09"}), True),
        Proposal("appendektomia", frozenset({"47.01", "47.09"}), False),
    ]


def test_a_diagnosis_term_may_rename_words_another_category_reads() -> None:
    titles = {
        "C50.9": "Nowotwór złośliwy piersi, nieokreślony",
        "D05.9": "Rak in situ piersi, nieokreślony",
    }
    codes = list(titles)
    procedure = Context(
        titles,
        {},
        len(codes),
        index := WordIndex([(titles[code].casefold(), 1.0) for code in codes], {}),
        (index,),
        {position: (code,) for position, code in enumerate(codes)},
        lambda code: code[:3],
        PolishMorphology(),
        frozenset(),
    )
    proposal = Proposal("rak piersi", frozenset({"C50.9"}), False)
    assert judge(procedure, proposal)[0] == "dictionary_reads_other_family"
    diagnosis = replace(procedure, renames_read_words=True)
    assert judge(diagnosis, proposal) == (
        "kept",
        "nowotwór złośliwy piersi nieokreślony",
    )
