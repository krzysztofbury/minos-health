"""The reduced NFZ table of codes reported for the same patients (#597)."""

import hashlib
import io
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from minos.domain.reference import ArtifactError
from minos.store import coded_together as store
from scripts.build_coded_together import (
    COLUMNS,
    KEPT,
    SOURCE,
    add_up,
    archive_rows,
    reduced,
    written,
)


def row(diagnosis: str, procedure: str, patients: str) -> list[str]:
    return ["07", "1", "Szpital; filia", "ul. A", diagnosis, procedure, "x", patients]


def test_counts_add_up_over_providers_and_a_hidden_one_counts_as_nothing() -> None:
    rows = [
        list(COLUMNS),
        row("K40.9", "53.03", "5"),
        row("K40.9", "53.03", "12"),
        row("K40.9", "53.03", "<5"),
        row("K40.3", "53.03", "<5"),
    ]
    assert add_up(rows) == {("K40.9", "53.03"): 17}


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [["OW"]],
        [list(COLUMNS), ["07"]],
        [list(COLUMNS), row("K40.9", "53.03", "")],
        [list(COLUMNS), row("K40.9", "53.03", "-5")],
    ],
)
def test_a_file_of_another_shape_is_refused(rows: list[list[str]]) -> None:
    with pytest.raises(ValueError, match="columns|number of patients"):
        _ = add_up(rows)


@pytest.mark.parametrize(
    ("diagnosis", "procedure"),
    [
        ("", "53.03"),
        ("K40.9 ", "53.03"),
        ("K40. 9", "53.03"),
        ("K409", "53.03"),
        ("K40.9", ""),
        ("K40.9", "53 .03"),
        ("K40.9", "53.03 1"),
        ("K40.9", "53."),
    ],
)
def test_a_value_without_the_shape_of_a_code_stops_the_build(
    diagnosis: str, procedure: str
) -> None:
    with pytest.raises(ValueError, match="not a code"):
        _ = add_up([list(COLUMNS), row(diagnosis, procedure, "<5")])


def test_the_shapes_of_the_pinned_file_are_codes() -> None:
    procedures = ["53.03", "99.99999", "100.01", "11", "100", "Q", "AA", "O35", "V101"]
    diagnoses = ["A09", "A99.9", "K39.10"]
    rows = [row(diagnosis, code, "5") for diagnosis in diagnoses for code in procedures]
    assert len(add_up([list(COLUMNS), *rows])) == len(rows)


def test_a_procedure_of_twenty_times_the_average_share_is_typical() -> None:
    """Of 2,000 patients 100 have K40.9: a share 20 times the average is 1 in 1."""
    typical = {("K40.9", "53.03"): 100, ("I10", "89.00"): 1900}
    assert reduced(typical)["diagnosis"] == {"K40.9": "53.03 100"}
    below = {**typical, ("I10", "53.03"): 1, ("I10", "89.00"): 1899}
    assert reduced(below)["diagnosis"] == {}
    assert reduced(below)["procedure"] == {"53.03": "K40.9 100 I10 1"}


def test_only_operations_of_chapters_up_to_86_are_kept() -> None:
    pairs = {
        ("K40.9", "86.04"): 9,
        ("K40.8", "87.04"): 9,
        ("K40.7", "100.01"): 9,
        ("K40.6", "O35"): 9,
        ("I10", "89.00"): 9000,
    }
    assert reduced(pairs) == {
        "diagnosis": {"K40.9": "86.04 9"},
        "procedure": {"86.04": "K40.9 9"},
    }


def test_the_first_codes_stay_by_patients_and_a_category_gives_way() -> None:
    subcodes = {(f"K{number}.1", "53.03"): 100 + number for number in range(20, 40)}
    pairs = {**subcodes, ("K39", "53.03"): 900, ("K39.10", "53.03"): 139}
    pairs |= {("N40", "53.03"): 500, ("I10", "89.00"): 90}
    kept = reduced(pairs)["procedure"]["53.03"].split()
    assert kept[:8] == ["N40", "500", "K39.10", "139", "K38.1", "138", "K37.1", "137"]
    assert len(kept) == 2 * KEPT


def archive(path: Path, text: str) -> Path:
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as packed:
        packed.writestr("pairs.csv", text)
    _ = path.write_bytes(content.getvalue())
    return path


def test_only_the_pinned_archive_is_read(tmp_path: Path) -> None:
    text = "\ufeff" + ";".join(COLUMNS) + '\n07;1;"A; B";x;K40.9;53.03;y;<5\n'
    path = archive(tmp_path / "pairs.zip", text)
    content = path.read_bytes()
    pinned = replace(
        SOURCE,
        file_size_bytes=len(content),
        file_sha256=hashlib.sha256(content).hexdigest(),
    )
    assert list(archive_rows(path, pinned)) == [
        list(COLUMNS),
        ["07", "1", "A; B", "x", "K40.9", "53.03", "y", "<5"],
    ]
    for other in (
        replace(pinned, file_sha256="0" * 64),
        replace(pinned, file_size_bytes=len(content) + 1),
    ):
        with pytest.raises(ValueError, match="pinned"):
            _ = list(archive_rows(path, other))


def test_a_written_table_reads_back() -> None:
    pairs = {("K40.9", "53.03"): 100, ("I10", "89.00"): 1900}
    table = store.decoded(written(SOURCE, pairs))
    assert table.source == SOURCE
    assert table.beside("diagnosis", "K40.9") == (("53.03", 100),)
    assert table.beside("procedure", "53.03") == (("K40.9", 100),)
    assert table.beside("diagnosis", "53.03") == ()


@pytest.mark.parametrize(
    ("kind", "code", "first"),
    [
        ("diagnosis", "K40.9", [("53.04", 27525), ("53.05", 17727), ("53.03", 11435)]),
        ("diagnosis", "K80.1", [("51.239", 19573)]),
        ("diagnosis", "L02.4", [("86.04", 1141)]),
        ("diagnosis", "S82.6", [("79.36", 3884)]),
        (
            "diagnosis",
            "M16.1",
            [("81.512", 12878), ("00.781", 9789), ("81.513", 9450)],
        ),
        ("procedure", "53.03", [("K40.9", 11435)]),
        ("procedure", "28.2", [("J35.0", 7740)]),
        ("procedure", "74.1", [("O82.0", 37694), ("O82.1", 32738)]),
        ("procedure", "81.543", [("M17.0", 709), ("M17.1", 262)]),
        ("procedure", "81.512", [("M16.0", 28647), ("M16.1", 12878), ("S72.0", 5066)]),
    ],
)
def test_the_shipped_table_answers_the_examples_of_the_issue(
    kind: store.Known, code: str, first: list[tuple[str, int]]
) -> None:
    table = store.coded_together()
    assert table.source == SOURCE
    assert list(table.beside(kind, code)[: len(first)]) == first


def test_a_changed_table_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    fresh: Callable[[], store.CodedTogether] = store.coded_together.__wrapped__
    assert fresh() == store.coded_together()
    monkeypatch.setattr(store, "CODED_TOGETHER_SHA256", "0" * 64)
    with pytest.raises(ArtifactError):
        _ = fresh()
