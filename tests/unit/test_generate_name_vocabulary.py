from scripts.generate_name_vocabulary import (
    Procedure,
    finished,
    normal_term,
    parse,
    prompt,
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
