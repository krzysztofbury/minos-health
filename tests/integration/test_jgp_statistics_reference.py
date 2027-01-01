import hashlib
import io
import json
import shutil
import sqlite3
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from minos.domain.reference import ArtifactError
from minos.http.app import create_app
from minos.http.jgp_pages import statistics_section
from minos.ingest.jgp_statistics import parse_report
from minos.ingest.jgp_statistics_extract import write_extract
from minos.ingest.jgp_statistics_manifest import ReportPin
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.jgp_statistics import (
    group_statistics,
    validate_jgp_statistics_binding,
)
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from minos.store.shared_figures import sharing_statistics
from tests.integration.test_conditions_receipt import reseal
from tests.integration.test_icd11_reference import icd11_bundle

FIXTURES = Path(__file__).parents[1] / "fixtures/jgp_statistics"
# Real excerpts of the July and August 2026 reports, with the same six groups.
REPORTS = (
    ("2026-07", 2724418, "20261001", "2026-10-01", 37),
    ("2026-08", 2834329, "20261020", "2026-10-20", 36),
)


def _report(root: Path, month: str, resource: int, folder: str, published: str,
            rows: int) -> dict[str, object]:  # fmt: skip
    content = (FIXTURES / f"raport-{month}-excerpt.xml").read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    _ = (root / "blobs/sha256" / digest).write_bytes(content)
    number = int(month[5:])
    raw: dict[str, object] = {
        "month": month,
        "resource_id": resource,
        "source_url": f"https://api.dane.gov.pl/media/resources/{folder}/raport_SZP_i_kardiologia_{month[:4]}_{number}.xml",
        "published_on": published,
        "sha256": digest,
        "size_bytes": len(content),
        "fetched_at": "2026-10-28T12:00:00Z",
        "group_rows": rows,
        "section_rows": 4,
    }
    # The same raw-to-extract path as scripts/extract_jgp_statistics.py.
    pin = ReportPin.model_validate_json(json.dumps(raw))
    figures = parse_report(io.BytesIO(content), pin)
    extract = write_extract(figures, pin)
    extract_digest = hashlib.sha256(extract).hexdigest()
    _ = (root / "blobs/sha256" / extract_digest).write_bytes(extract)
    return {
        **raw,
        "extract": {
            "sha256": extract_digest,
            "size_bytes": len(extract),
            "group_figures": len(figures.groups),
            "section_figures": len(figures.sections),
        },
    }


def _dataset(root: Path, **changes: object) -> str:
    base = read_artifact_manifest(icd11_bundle(root)).dataset
    statistics = {
        "release_id": "jgp-statistics-excerpt",
        "dataset": "https://dane.gov.pl/pl/dataset/2581",
        "publisher": "Narodowy Fundusz Zdrowia",
        "license": "CC0 1.0",
        "notices": ["Excerpts of the July and August 2026 reports."],
        "reports": [_report(root, *report) for report in REPORTS],
    }
    return json.dumps(
        {**base.model_dump(mode="json"), "jgp_statistics": statistics, **changes}
    )


def _statistics(root: Path) -> DatasetManifest:
    return DatasetManifest.model_validate_json(_dataset(root))


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    root = tmp_path_factory.mktemp("statistics")
    manifest = _statistics(root)
    first, second = root / "first", root / "second"
    _ = build_reference_artifact(manifest, root, first)
    _ = build_reference_artifact(manifest, root, second)
    return first, second


def test_statistics_build_with_identical_bytes(
    built: tuple[Path, Path],
) -> None:
    first, second = (read_artifact_manifest(path) for path in built)
    # Figures are integers parsed from decimal text, so two builds agree.
    assert first.database_sha256 == second.database_sha256
    assert first.row_counts["jgp_statistics_report"] == 2
    connection = sqlite3.connect(f"file:{built[0] / 'minos.db'}?mode=ro", uri=True)
    try:
        rows = cast(
            list[tuple[str, str, int, int | None, int, int | None]],
            connection.execute(
                """SELECT month, report_month, age_months, hospitalizations,
                suppressed, points_ten_thousandths FROM jgp_group_statistic
                WHERE code = 'A14' AND hospital_level = 'POZA PSZ' ORDER BY month"""
            ).fetchall(),
        )
        # A later report revises a month: both figures stay, keyed by report.
        revised = cast(
            list[tuple[str, int]],
            connection.execute(
                """SELECT report_month, hospitalizations FROM jgp_section_statistic
                WHERE month = '2026-07' AND admission = 'planned'
                AND character = 'procedural'
                AND section = 'A Choroby układu nerwowego' ORDER BY report_month"""
            ).fetchall(),
        )
        groups, suppressed = cast(
            tuple[int, int],
            connection.execute(
                "SELECT count(*), sum(suppressed) FROM jgp_group_statistic"
            ).fetchone(),
        )
    finally:
        connection.close()
    # A14 outside PSZ: July 2026 twice, as each report saw it, and August 2026.
    assert rows == [
        ("2026-07", "2026-07", 0, None, 1, 167696600),
        ("2026-07", "2026-08", 1, None, 1, 167696600),
        ("2026-08", "2026-08", 0, None, 1, 82419000),
    ]
    assert revised == [("2026-07", 784), ("2026-08", 900)]
    assert first.row_counts["jgp_group_statistic"] == groups
    assert 0 < suppressed < groups


def test_the_stored_release_must_be_the_manifest_release(
    built: tuple[Path, Path],
) -> None:
    statistics = read_artifact_manifest(built[0]).dataset.jgp_statistics
    assert statistics is not None
    connection = sqlite3.connect(f"file:{built[0] / 'minos.db'}?mode=ro", uri=True)
    try:
        validate_jgp_statistics_binding(connection, statistics)
        for other in (
            statistics.model_copy(update={"release_id": "jgp-statistics-other"}),
            None,
        ):
            with pytest.raises(ArtifactError, match="binding does not match"):
                validate_jgp_statistics_binding(connection, other)
    finally:
        connection.close()


def test_a_bundle_with_other_reports_than_its_manifest_is_refused(
    built: tuple[Path, Path], tmp_path: Path
) -> None:
    bundle = tmp_path / "copy"
    _ = shutil.copytree(built[0], bundle)
    reseal(bundle, "UPDATE jgp_statistics_release SET manifest_json='{}'")
    with pytest.raises(ArtifactError, match="binding does not match"):
        with open_reference_bundle(bundle):
            pytest.fail("a bundle with other reports was opened")


def test_statistics_need_a_dataset_with_the_maps(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="extend an ICD-11 map dataset"):
        _ = DatasetManifest.model_validate_json(_dataset(tmp_path, icd11_maps=None))


def _share_in_a_new_report(
    connection: sqlite3.Connection, row: dict[str, object]
) -> None:
    _ = connection.execute("BEGIN")
    for table in (
        "jgp_group_statistic_record",
        "jgp_section_statistic_record",
        "jgp_statistics_section",
        "jgp_statistics_level",
        "jgp_statistics_report",
    ):
        _ = connection.execute(f"DELETE FROM {table}")
    with sharing_statistics(connection):
        _ = connection.execute(
            "INSERT INTO jgp_statistics_report VALUES (?, ?, '2030-09-28', ?)",
            (row["release_id"], row["report_month"], "0" * 64),
        )
        _ = connection.execute(
            "INSERT INTO jgp_group_statistic VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(row.values()),
        )


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("month", "2020-01"),  # disagrees with its age at the report
        ("month", "2026-19"),
        ("hospital_level", "SZPITAL IV STOPNIA"),
        ("points_ten_thousandths", None),  # with no count either: no figure at all
    ],
)
def test_the_build_refuses_rows_the_parser_never_writes(
    built: tuple[Path, Path], tmp_path: Path, column: str, value: object
) -> None:
    copy = tmp_path / "minos.db"
    _ = copy.write_bytes((built[0] / "minos.db").read_bytes())
    connection = sqlite3.connect(copy)
    try:
        row = cast(
            dict[str, object],
            dict(
                zip(
                    (
                        "release_id code hospital_level month report_month "
                        + "age_months section hospitalizations suppressed "
                        + "points_ten_thousandths"
                    ).split(),
                    cast(
                        tuple[object, ...],
                        connection.execute(
                            """SELECT * FROM jgp_group_statistic WHERE code = 'A22'
                            AND hospital_level = 'POZA PSZ' AND month = '2025-08'"""
                        ).fetchone(),
                    ),
                    strict=True,
                )
            ),
        )
        row |= {"month": "2029-08", "report_month": "2030-08"}
        _share_in_a_new_report(connection, row)
        connection.rollback()
        row[column] = value
        if column == "points_ten_thousandths":
            row["hospitalizations"] = None
        with pytest.raises(
            (sqlite3.IntegrityError, ArtifactError),
            match="CHECK|reports: jgp_group_statistic$",
        ):
            _share_in_a_new_report(connection, row)
    finally:
        connection.close()


# Coverage by hand: report R covers R, R-1 and R-12 (#283), independent of the
# reader. Each month's figure comes from the newest report in this table.
COVERING = {
    "2025-07": "2026-07",
    "2025-08": "2026-08",
    "2026-06": "2026-07",
    "2026-07": "2026-08",
    "2026-08": "2026-08",
}


@pytest.mark.parametrize("code", ["N01", "A22"])
def test_each_covered_month_comes_from_its_newest_report(
    built: tuple[Path, Path], code: str
) -> None:
    connection = sqlite3.connect(f"file:{built[0] / 'minos.db'}?mode=ro", uri=True)
    try:
        statistics = group_statistics(connection, code)
        expected = {
            month: cast(
                tuple[int, int],
                connection.execute(
                    """SELECT coalesce(sum(hospitalizations), 0)
                    + coalesce(sum(suppressed), 0),
                    coalesce(sum(points_ten_thousandths), 0)
                    FROM jgp_group_statistic
                    WHERE code = ? AND month = ? AND report_month = ?""",
                    (code, month, report),
                ).fetchone(),
            )
            for month, report in COVERING.items()
        }
    finally:
        connection.close()
    assert statistics is not None
    months = cast(list[dict[str, object]], statistics["months"])
    # July and August 2025 come from reports a year later: settled. The 2026
    # months come from reports at most a month later: provisional.
    assert [
        (item["month"], item["report_month"], item["provisional"]) for item in months
    ] == [
        (month, report, not month.startswith("2025"))
        for month, report in COVERING.items()
    ]
    assert {
        cast(str, item["month"]): (
            cast(dict[str, int], item["hospitalizations"])["min"],
            item["points_ten_thousandths"],
        )
        for item in months
    } == expected
    if code == "A22":
        # No A22 row in the August report for August 2026: a zero, never an
        # older figure.
        assert expected["2026-08"] == (0, 0)
    mature = cast(dict[str, object], statistics["mature"])
    assert (mature["from"], mature["to"], mature["months"]) == ("2025-07", "2025-08", 2)


def test_the_page_panel_names_its_window_and_provisional_months(
    built: tuple[Path, Path],
) -> None:
    connection = sqlite3.connect(f"file:{built[0] / 'minos.db'}?mode=ro", uri=True)
    try:
        statistics = group_statistics(connection, "N01")
    finally:
        connection.close()
    assert statistics is not None
    html = statistics_section(statistics)
    assert "od 07.2025 do 08.2025 (2 mies.)" in html
    assert html.count("(dane wstępne)") == 3
    assert "punkty rozliczone według NFZ, nie punkty bazowe katalogu" in html
    assert html.count('<div class="table-scroll"') == 2
    assert html.count('<div class="table-scroll" tabindex="0" role="region"') == 2


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ("points_ten_thousandths = NULL", "points_ten_thousandths"),
        ("hospitalizations = NULL, suppressed = 0", "hospitalizations"),
    ],
    ids=["points", "hospitalizations"],
)
def test_a_cell_without_a_value_leaves_its_totals_unknown(
    built: tuple[Path, Path], tmp_path: Path, change: str, field: str
) -> None:
    database = tmp_path / "minos.db"
    _ = shutil.copyfile(built[0] / "minos.db", database)
    connection = sqlite3.connect(database)
    try:
        cell = cast(
            tuple[int, str, str],
            connection.execute(
                """SELECT age_months, report_month, hospital_level
                FROM jgp_group_statistic
                WHERE code = 'N01' AND hospitalizations IS NOT NULL AND month = '2025-07'
                ORDER BY report_month DESC, hospital_level LIMIT 1"""
            ).fetchone(),
        )
        statement = f"""UPDATE jgp_group_statistic_record SET {change}
            WHERE code = 'N01' AND age_months = ?
            AND report_id = (SELECT id FROM jgp_statistics_report WHERE report_month = ?)
            AND level_id = (SELECT id FROM jgp_statistics_level WHERE name = ?)"""
        assert connection.execute(statement, cell).rowcount == 1
        statistics = group_statistics(connection, "N01")
    finally:
        connection.close()
    assert statistics is not None
    months = cast(list[dict[str, object]], statistics["months"])
    assert [item["month"] for item in months if item[field] is None] == ["2025-07"]
    mature = cast(dict[str, object], statistics["mature"])
    assert mature[field] is None
    levels = cast(list[dict[str, object]], mature["levels"])
    assert [item["hospital_level"] for item in levels if item[field] is None] == [
        cell[2]
    ]
    assert len(levels) > 1
    # Month, window and level rows: a zero here would read as none settled.
    assert statistics_section(statistics).count("brak danych") == 3


def test_a_bundle_without_reports_has_no_statistics(tmp_path: Path) -> None:
    with TestClient(create_app(icd11_bundle(tmp_path))) as client:
        answer = cast(
            dict[str, object], client.get("/api/v1/jgp/2026-07-01/groups/A01").json()
        )
    assert "group" in answer and "statistics" not in answer


def test_a_group_without_settlements_says_so_on_api_and_page(
    built: tuple[Path, Path],
) -> None:
    with TestClient(create_app(built[0])) as client:
        answer = cast(
            dict[str, dict[str, object]],
            client.get("/api/v1/jgp/2026-07-01/groups/A01").json(),
        )
        page = client.get("/jgp/2026-07-01/A01").text
    assert answer["statistics"]["months"] == []
    assert answer["statistics"]["source"] == {
        "dataset": "https://dane.gov.pl/pl/dataset/2581",
        "publisher": "Narodowy Fundusz Zdrowia",
        "license": "CC0 1.0",
        "release_id": "jgp-statistics-excerpt",
    }
    assert "Rozliczenia NFZ" in page
    assert "nie wykazują rozliczeń tej grupy" in page
