"""A bundle keeps NFZ figures and the WHO map under short keys (#497)."""

import json
import shutil
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import cast, override

import pytest

from minos.domain.reference import ArtifactError, QueryLimitError
from minos.ingest import reference_artifact
from minos.ingest.icd11_maps_manifest import Icd11Maps
from minos.ingest.jgp_statistics import AGES, LEVELS, month_before
from minos.ingest.jgp_statistics_manifest import JgpStatistics
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store import icd11_maps, name_search, record_staging
from minos.store.artifact import DATABASE_NAME, canonical_json
from minos.store.icd11_maps import map_rows
from minos.store.jgp_statistics import group_statistics
from minos.store.reference import read_artifact_manifest
from minos.store.reference_build import initialize_reference
from minos.store.shared_figures import (
    sharing_maps,
    sharing_statistics,
    validate_figure_records,
)
from minos.store.shared_records import validate_shared_records
from tests.integration.test_candidate_history import (
    _live,  # pyright: ignore[reportPrivateUsage]
)
from tests.integration.test_shared_records import PRODUCTION, SHARED

MONTHS = tuple(f"2026-{number:02}" for number in range(1, 9))
PINNED = DatasetManifest.model_validate_json(PRODUCTION.read_bytes())
STATISTICS = cast(JgpStatistics, PINNED.jgp_statistics)
MAPS = cast(Icd11Maps, PINNED.icd11_maps)

type Rows = list[tuple[object, ...]]
type Mapped = tuple[
    str, int, str | None, str | None, str | None, str | None, str | None
]


class Counted(sqlite3.Connection):
    """Counts every operation, also where a query budget would count thousands."""

    count: int = 0

    @override
    def set_progress_handler(
        self, progress_handler: Callable[[], int | None] | None, n: int
    ) -> None:
        return

    def _step(self) -> int:
        self.count += 1
        return 0

    def cost(self, read: Callable[[sqlite3.Connection], object]) -> tuple[int, object]:
        super().set_progress_handler(self._step, 1)
        self.count = 0
        answer = read(self)
        super().set_progress_handler(None, 0)
        return self.count, answer


def _figures(month: str) -> Iterator[tuple[object, ...]]:
    """A01 is revised in every report, A02 ends, A03 starts and A04 changes section."""
    number = int(month[5:])
    codes = {
        "A01": ("A Nerwy", 100 + number),
        "A02": ("A Nerwy", 7) if number <= 3 else None,
        "A03": ("B Oko", None) if number >= 6 else None,
        "A04": ("A Nerwy" if number < 5 else "B Oko", 9),
        **{f"C{place:02}": ("C Serce", 20) for place in range(40)},
    }
    for code, figure in codes.items():
        if figure is None:
            continue
        section, count = figure
        for age in AGES:
            for level in sorted(LEVELS)[: 2 if code == "A01" else 1]:
                yield (
                    "statistics",
                    code,
                    level,
                    month_before(month, age),
                    month,
                    age,
                    section,
                    None if count is None else count + age,
                    int(count is None),
                    None if code == "A04" else 1000 * number + age,
                )


def _sections(month: str) -> Iterator[tuple[object, ...]]:
    for section in ("A Nerwy", "D Tylko sekcja")[: 2 if month < "2026-05" else 1]:
        for admission in ("planned", "other"):
            for age in AGES:
                covered = month_before(month, age)
                yield (
                    *("statistics", section, admission, "procedural", covered, month),
                    *(age, int(month[5:]), 0, None, 415),
                )


def _with_figures(months: tuple[str, ...]) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", autocommit=True, factory=Counted)
    _ = connection.execute("BEGIN")
    initialize_reference(connection, SHARED)
    _ = connection.execute(
        "INSERT INTO jgp_statistics_release VALUES ('statistics', ?)",
        (canonical_json(STATISTICS).decode(),),
    )
    with sharing_statistics(connection):
        for month in months:
            _ = connection.execute(
                "INSERT INTO jgp_statistics_report VALUES ('statistics', ?, ?, ?)",
                (month, f"{month}-28", "0" * 64),
            )
            _ = connection.executemany(
                f"INSERT INTO jgp_group_statistic VALUES ({','.join('?' * 10)})",
                _figures(month),
            )
            _ = connection.executemany(
                f"INSERT INTO jgp_section_statistic VALUES ({','.join('?' * 11)})",
                _sections(month),
            )
    validate_figure_records(connection)
    _ = connection.execute("ANALYZE")
    return connection


def _all(
    connection: sqlite3.Connection, sql: str, values: tuple[object, ...] = ()
) -> Rows:
    return cast(Rows, connection.execute(sql, values).fetchall())


@pytest.fixture(scope="module")
def eight() -> Iterator[Counted]:
    with closing(_with_figures(MONTHS)) as connection:
        yield cast(Counted, connection)


@pytest.mark.parametrize("table", ["jgp_group_statistic", "jgp_section_statistic"])
def test_eight_reports_show_the_figures_they_were_given(
    eight: Counted, table: str
) -> None:
    given = _figures if table == "jgp_group_statistic" else _sections
    rows = [row for month in MONTHS for row in given(month)]
    assert len(rows) > 20
    assert Counter(_all(eight, f"SELECT * FROM {table}")) == Counter(rows)


def _expected_months(code: str) -> list[tuple[str, str, int, int | None]]:
    """Each covered month, the newest report about it and that report's figures."""
    newest = {
        month_before(month, age): (month, age) for month in MONTHS for age in AGES
    }
    found: list[tuple[str, str, int, int | None]] = []
    for covered, (month, age) in sorted(newest.items()):
        rows = [row for row in _figures(month) if row[1] == code and row[5] == age]
        counts = [cast(int, row[7]) for row in rows if row[7] is not None]
        points = [cast(int | None, row[9]) for row in rows]
        total = None if None in points else sum(cast(list[int], points))
        least = sum(counts) + sum(cast(int, row[8]) for row in rows)
        found.append((covered, month, least, total))
    return found


@pytest.mark.parametrize("code", ["A01", "A02", "A03", "A04"])
def test_a_group_reads_the_figures_of_the_newest_report(
    eight: Counted, code: str
) -> None:
    answer = cast(dict[str, object], group_statistics(eight, code))
    assert [
        (
            item["month"],
            item["report_month"],
            cast(dict[str, int], item["hospitalizations"])["min"],
            item["points_ten_thousandths"],
        )
        for item in cast(list[dict[str, object]], answer["months"])
    ] == _expected_months(code)


def test_a_group_no_report_names_has_no_months(eight: Counted) -> None:
    answer = cast(dict[str, object], group_statistics(eight, "Z99"))
    assert not answer["months"]


@pytest.mark.parametrize("reports", [1, 8])
def test_a_group_costs_nothing_for_the_groups_beside_it(reports: int) -> None:
    def read(connection: sqlite3.Connection) -> object:
        return group_statistics(connection, "A02")

    with closing(_with_figures(MONTHS[:reports])) as opened:
        # Why: the first read on a connection also loads the schema.
        _ = read(opened)
        before, _ = cast(Counted, opened).cost(read)
        _ = opened.execute(
            """INSERT INTO jgp_group_statistic_record
            SELECT 'X' || value, report_id, age_months, level_id, section_id,
                hospitalizations, suppressed, points_ten_thousandths
            FROM jgp_group_statistic_record, json_each(?) WHERE code = 'A01'""",
            (json.dumps(list(range(300))),),
        )
        after, answer = cast(Counted, opened).cost(read)
    assert answer
    assert after == before
    # Why: this group left the reports after the third, so later ones add no row.
    if reports == 8:
        with closing(_with_figures(MONTHS[:3])) as opened:
            _ = read(opened)
            third, _ = cast(Counted, opened).cost(read)
        assert before <= third + 200


def test_the_name_search_ranks_by_the_settlements_of_every_report(
    eight: Counted,
) -> None:
    read = name_search._settled  # pyright: ignore[reportPrivateUsage]
    cost, answer = eight.cost(read)
    # Why: A03 has only suppressed counts and still ranks as a settled group.
    settled = cast(dict[str, int], answer)
    assert settled["A01"] == 2 * sum(range(101, 109))
    assert (settled["A02"], settled["A03"]) == (21, 0)
    with closing(_with_figures(MONTHS[:1])) as opened:
        once, _ = cast(Counted, opened).cost(read)
    assert cost <= once * 8 * 1.1


ROWS: tuple[Mapped, ...] = (
    ("10to11_one", 9, "E11", "Cukrzyca", "5A11", "u/1", "Diabetes"),
    ("10to11_many", 7, "E11", "Cukrzyca", "5A11", "u/1", "Diabetes"),
    ("10to11_many", 3, "E11", "Cukrzyca", None, None, None),
    ("10to11_many", 12, "E11", "Cukrzyca", "5A13", "u/3", "Diabetes"),
    ("11to10_one", 5, "E11", "Cukrzyca", "5A11", "u/1", "Diabetes"),
    ("11to10_one", 2, "E11", None, "5A11", "u/1", "Diabetes"),
    ("11to10_one", 4, None, "Zespół", "5A11", "u/2", "Diabetes"),
    ("10to11_many", 5, "E11", "Cukrzyca inna", "5A13", "u/3", "Diabetes"),
    ("11to10_one", 8, "E13", "Trzecia", "5A11", "u/1", "Diabetes mellitus"),
    ("11to10_one", 6, "E12", "Inna", "5A12", "u/4", "Other"),
    ("10to11_one", 4, "E12", "Inna", "5A12", "u/4", "Other"),
    ("10to11_one", 5, None, "Bez kodu", "5A12", "u/4", "Other"),
)


def _maps(release: int, *, changed: bool) -> Iterator[tuple[object, ...]]:
    """Each release renames one title, ends one row and starts one."""
    for kind, row, code, title, *target in ROWS:
        if changed and (kind, row) == ("10to11_many", 12) and release > 3:
            continue
        named = f"{title} {release}" if changed and code == "E12" else title
        yield f"map-{release}", kind, row, code, named, *target
    if changed:
        yield (f"map-{release}", "11to10_one", 90 + release, "E11", "Cukrzyca",
               f"5B{release}", "u/9", "New")  # fmt: skip


def _with_maps(releases: range, *, changed: bool = True) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", autocommit=True, factory=Counted)
    _ = connection.execute("BEGIN")
    initialize_reference(connection, SHARED)
    with sharing_maps(connection):
        for release in releases:
            _ = connection.executemany(
                f"INSERT INTO icd11_map_row VALUES ({','.join('?' * 8)})",
                _maps(release, changed=changed),
            )
    _ = connection.execute("ANALYZE")
    return connection


def _map(
    release: int, system: str, code: str
) -> Callable[[sqlite3.Connection], object]:
    named = MAPS.model_copy(update={"release_id": f"map-{release}"})
    return lambda connection: map_rows(connection, named, system, code)


CODES = (("icd10-pl", "E11"), ("icd10-pl", "E12"), ("icd11-pl", "5A11"),
         ("icd11-pl", "5A12"))  # fmt: skip


def test_the_map_lists_the_rows_of_a_code_by_table_and_row() -> None:
    expected = {
        ("icd10-pl", "E11"): [ROWS[2], ROWS[7], ROWS[1], ROWS[3], ROWS[0]],
        ("icd11-pl", "5A11"): [ROWS[5], ROWS[6], ROWS[4], ROWS[8]],
        ("icd10-pl", "5A11"): [],
        ("icd11-pl", "E11"): [],
        ("icd9-pl", "E11"): [],
    }
    with closing(_with_maps(range(1, 9), changed=False)) as connection:
        for (system, code), rows in expected.items():
            found = cast(list[dict[str, object]], _map(2, system, code)(connection))
            assert [tuple(row.values()) for row in found] == rows


@pytest.mark.parametrize("changed", [False, True], ids=["repeated", "changed"])
def test_a_map_costs_the_same_beside_seven_other_releases(*, changed: bool) -> None:
    with closing(_with_maps(range(1, 9), changed=changed)) as beside:
        for release in (1, 4, 8):
            only = range(release, release + 1)
            with closing(_with_maps(only, changed=changed)) as alone:
                for system, code in CODES:
                    read = _map(release, system, code)
                    cost, answer = cast(Counted, beside).cost(read)
                    expected, own = cast(Counted, alone).cost(read)
                    assert answer
                    assert answer == own
                    # Why: a title that eight releases rename is eight entries of one code.
                    allowed = 200 if changed else 5
                    assert cost <= expected + allowed


def test_a_code_costs_the_same_however_many_others_the_map_has() -> None:
    with closing(_with_maps(range(1, 2), changed=False)) as opened:
        connection = cast(Counted, opened)
        reads = [_map(1, system, code) for system, code in CODES]
        # Why: the first read on a connection also loads the schema.
        before = [connection.cost(read) for read in reads + reads][len(reads) :]
        numbers = (json.dumps(list(range(1000, 3000))),)
        for statement in (
            "INSERT INTO icd11_map_icd10 SELECT value, 'X' || value, 'x' FROM json_each(?)",
            "INSERT INTO icd11_map_icd11 SELECT value, 'X' || value, 'u', 'x' FROM json_each(?)",
            """INSERT INTO icd11_map_record SELECT source.id, value, value, value
            FROM json_each(?), icd11_map_table AS source""",
        ):
            assert connection.execute(statement, numbers).rowcount >= 2000
        # Why: the build ends with this, and SQLite plans the read from it.
        _ = connection.execute("ANALYZE")
        after = [connection.cost(read) for read in reads + reads][len(reads) :]
    for (cost, answer), (later, same) in zip(before, after, strict=True):
        assert answer
        assert same == answer
        assert later <= cost + 20


def test_a_code_with_too_many_map_rows_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with closing(_with_maps(range(1, 2), changed=False)) as connection:
        monkeypatch.setattr(icd11_maps, "MAX_ROWS_PER_CODE", 5)
        assert _map(1, "icd10-pl", "E11")(connection)
        monkeypatch.setattr(icd11_maps, "MAX_ROWS_PER_CODE", 4)
        with pytest.raises(QueryLimitError, match="exceed bound"):
            _ = _map(1, "icd10-pl", "E11")(connection)


@pytest.mark.parametrize(
    ("statement", "fault"),
    [
        (
            "INSERT INTO jgp_statistics_section (name) VALUES ('Z')",
            "jgp_statistics_section",
        ),
        (
            "DELETE FROM jgp_group_statistic_record WHERE level_id = 2",
            "jgp_statistics_level",
        ),
        (
            "INSERT INTO icd11_map_table (release_id, kind) VALUES ('other', '10to11_one')",
            "icd11_map_table",
        ),
        ("INSERT INTO icd11_map_icd10 (code) VALUES ('Z')", "icd11_map_icd10"),
        ("INSERT INTO icd11_map_icd11 (code) VALUES ('Z')", "icd11_map_icd11"),
        (
            "UPDATE icd11_map_icd10 SET title = 'Same', code = 'E12' WHERE code IS 'E12' OR code IS NULL",
            "icd11_map_icd10",
        ),
        (
            "UPDATE icd11_map_icd11 SET code = 'Z', uri = 'u', title = NULL",
            "icd11_map_icd11",
        ),
    ],
)
def test_the_build_refuses_an_entry_unnamed_or_stored_twice(
    statement: str, fault: str
) -> None:
    connection = (
        _with_maps(range(1, 3)) if "icd11" in statement else _with_figures(MONTHS[:2])
    )
    with closing(connection):
        validate_figure_records(connection)
        assert connection.execute(statement).rowcount > 0
        with pytest.raises(ArtifactError, match=f"inconsistent: {fault}$"):
            validate_figure_records(connection)


def test_a_build_checks_the_figures_with_its_other_records(
    bundle: Path, tmp_path: Path
) -> None:
    manifest = read_artifact_manifest(bundle).dataset
    database = shutil.copy(bundle / DATABASE_NAME, tmp_path)
    with closing(sqlite3.connect(database)) as connection:
        validate_shared_records(connection, manifest)
        _ = connection.execute("INSERT INTO icd11_map_icd10 (code) VALUES ('Z')")
        with pytest.raises(ArtifactError, match="inconsistent: icd11_map_icd10"):
            validate_shared_records(connection, manifest)


def test_a_section_only_its_own_figures_name_is_kept(
    eight: Counted,
) -> None:
    validate_figure_records(eight)
    assert _all(
        eight,
        "SELECT count(*) FROM jgp_section_statistic WHERE section = 'D Tylko sekcja'",
    ) == [(4 * 2 * len(AGES),)]


@pytest.mark.parametrize(
    ("change", "table"),
    [
        (
            "UPDATE jgp_group_statistic_record SET section_id = 1 WHERE section_id = 2",
            "group",
        ),
        ("DELETE FROM jgp_section_statistic_record WHERE age_months = 0", "section"),
        ("UPDATE main.jgp_statistics_report SET published_on = '2026-01-01'", "report"),
        ("UPDATE icd11_map_icd11 SET title = 'x'", "map"),
    ],
)
def test_figures_and_rows_the_records_do_not_reproduce_are_refused(
    monkeypatch: pytest.MonkeyPatch, change: str, table: str
) -> None:
    run = record_staging.run_statements

    def lossy(connection: sqlite3.Connection, path: str) -> None:
        run(connection, path)
        assert connection.execute(change).rowcount > 0

    monkeypatch.setattr("minos.store.shared_figures.run_statements", lossy)
    named = {
        "group": "the monthly reports: jgp_group_statistic",
        "section": "the monthly reports: jgp_section_statistic",
        "report": "the monthly reports: jgp_statistics_report",
        "map": "the ICD-11 map: icd11_map_row",
    }
    with pytest.raises(ArtifactError, match=f"do not reproduce {named[table]}$"):
        if table == "map":
            _ = _with_maps(range(1, 2))
        else:
            _ = _with_figures(MONTHS[:2])


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _live(tmp_path_factory.mktemp("figures"))


def test_a_bundle_is_packed_and_leaves_no_other_file(
    bundle: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unpacked(_connection: sqlite3.Connection, _database: Path) -> None:
        return

    monkeypatch.setattr(reference_artifact, "_pack", unpacked)
    loose = tmp_path / "loose"
    manifest = read_artifact_manifest(bundle)
    root = bundle.parent
    _ = build_reference_artifact(manifest.dataset, root, loose)
    size = read_artifact_manifest(loose).database_size_bytes
    assert manifest.database_size_bytes < size
    with (
        closing(sqlite3.connect(loose / DATABASE_NAME)) as before,
        closing(sqlite3.connect(bundle / DATABASE_NAME)) as after,
    ):
        assert Counter(after.iterdump()) == Counter(before.iterdump())
    assert {item.name for item in bundle.iterdir()} == {
        DATABASE_NAME,
        "manifest.json",
        "review.txt",
    }


def test_a_damaged_packed_file_is_refused(tmp_path: Path) -> None:
    database = tmp_path / DATABASE_NAME
    with closing(sqlite3.connect(database, autocommit=True)) as connection:
        _ = connection.executescript(
            """CREATE TABLE fact (value INTEGER CHECK (value > 0));
            PRAGMA ignore_check_constraints = ON; INSERT INTO fact VALUES (0);"""
        )
        with pytest.raises(ArtifactError, match="packed reference database"):
            reference_artifact._pack(connection, database)  # pyright: ignore[reportPrivateUsage]


def test_a_build_refuses_a_synonym_its_dictionary_does_not_name(
    bundle: Path, tmp_path: Path
) -> None:
    dataset = read_artifact_manifest(bundle).dataset
    [synonym] = dataset.search_synonyms
    absent = synonym.model_copy(update={"source_wording": "brak takiego opisu"})
    wrong = dataset.model_copy(update={"search_synonyms": (absent,)})
    with pytest.raises(ArtifactError, match="wording is absent"):
        _ = build_reference_artifact(wrong, bundle.parent, tmp_path / "wrong")
