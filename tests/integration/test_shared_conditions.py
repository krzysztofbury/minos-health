"""Schema 14 keeps a JGP membership once for the acts that repeat it (#497)."""

import json
import shutil
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Literal, cast, override

import pytest
from fastapi.testclient import TestClient

from minos.domain.jgp_ruleset import NoRulesetForDate
from minos.domain.reference import ArtifactError
from minos.http.app import create_app
from minos.ingest.reference_reconciliation import conditions_reconciliation_lines
from minos.store import name_search, record_staging, search_jgp, shared_conditions
from minos.store.artifact import DATABASE_NAME
from minos.store.bundle_cache import BundleCache
from minos.store.grouper_bundle import load_graph
from minos.store.jgp_condition_reference import (
    code_memberships,
    group_conditions,
    list_members,
)
from minos.store.jgp_conditions import resolve_characteristics
from minos.store.jgp_ruleset import (
    catalog_index,
    catalog_section,
    resolve_ruleset,
)
from minos.store.membership_records import build_membership_records
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from minos.store.reference_build import reference_sql, tables_for
from minos.store.release_diff import compare_bundles
from minos.store.shared_procedures import shared_procedures
from minos.store.shared_records import validate_shared_records
from scripts.compare_reference_bundles import compare
from tests.fixtures.grouping_interface import grouping_body
from tests.fixtures.jgp_acts import (
    ACTS,
    GENERAL,
    WARD,
    Act,
    acts_dataset,
    build_acts,
    group,
)

type Catalog = Literal["1a", "1ae"]
type Request = tuple[str, dict[str, object] | None]
type Rows = list[tuple[object, ...]]

CONTEXTS: tuple[tuple[str, Catalog], ...] = (
    ("act-46", "1a"),
    ("act-74", "1a"),
    ("act-74", "1ae"),
    ("act-102", "1a"),
    ("act-102", "1ae"),
)
# Why: a day before every act, one that only the first governs and one of the last.
DAYS = ("2026-04-30", "2026-06-10", "2026-07-10")


@pytest.fixture(scope="module")
def bundles(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("shared-conditions")
    dataset = acts_dataset(root)
    return {
        "copied": build_acts(root, dataset, None),
        "shared": build_acts(root, dataset, "shared"),
        "again": build_acts(root, dataset, "shared", "again"),
    }


@pytest.fixture
def connections(bundles: dict[str, Path]) -> Iterator[dict[str, sqlite3.Connection]]:
    with (
        open_reference_bundle(bundles["copied"]) as (copied, _),
        open_reference_bundle(bundles["shared"]) as (shared, _),
    ):
        yield {"copied": copied, "shared": shared}


def _all(
    connection: sqlite3.Connection, sql: str, values: Sequence[object] = ()
) -> Rows:
    return cast(Rows, connection.execute(sql, tuple(values)).fetchall())


def test_both_formats_hold_the_same_acts(bundles: dict[str, Path]) -> None:
    copied, shared, again = (
        read_artifact_manifest(bundles[name]) for name in ("copied", "shared", "again")
    )
    assert (copied.schema_version, shared.schema_version) == (13, 14)
    assert shared.database_sha256 == again.database_sha256
    assert compare(bundles["copied"], bundles["shared"])[1] == []
    for table, count in copied.row_counts.items():
        assert shared.row_counts[table] == count, table
    for table, records in {
        "search_jgp_member": "jgp_member_record",
        "search_jgp_count": "jgp_count_record",
        "directional_member": "list_content",
        "characteristics_evidence": "evidence_text",
    }.items():
        assert 0 < shared.row_counts[records] < shared.row_counts[table], table


def test_every_stored_table_is_named_for_the_checks(bundles: dict[str, Path]) -> None:
    with closing(sqlite3.connect(bundles["shared"] / DATABASE_NAME)) as connection:
        stored = {
            name
            for (name,) in _all(
                connection,
                """SELECT name FROM pragma_table_list WHERE schema = 'main'
                AND type IN ('table', 'view') AND name NOT LIKE 'sqlite~_%' ESCAPE '~'""",
            )
        }
    changes = {"jgp_change", "jgp_membership", "terminology_change"}
    assert stored - {*tables_for(14)} == {
        *changes,
        "build_metadata",
        "description_text",
        "reference_line",
        "schema_migration",
        "search_document_words",
        "terminology_record",
    }


@pytest.mark.parametrize(
    ("statement", "table"),
    [
        (f"UPDATE {record} SET {column} = {value}", record)
        for record, column, value in (
            ("jgp_member_record", "group_code", "group_code || 'X'"),
            ("jgp_count_record", "group_count", "group_count + 1"),
            ("list_content", "marks_json", "'[1]'"),
            ("evidence_text", "source_text", "'x'"),
            ("directional_list_record", "label", "'x'"),
            ("group_condition_record", "interpretation_status", "'unsupported'"),
        )
    ],
)
def test_the_comparison_finds_a_changed_act(
    bundles: dict[str, Path], tmp_path: Path, statement: str, table: str
) -> None:
    changed = shutil.copytree(bundles["shared"], tmp_path / "changed")
    (changed / DATABASE_NAME).chmod(0o600)
    with closing(sqlite3.connect(changed / DATABASE_NAME)) as connection:
        assert connection.execute(statement).rowcount > 0
        connection.commit()
    shown = {
        "jgp_member_record": "search_jgp_member",
        "jgp_count_record": "search_jgp_count",
        "list_content": "directional_member",
        "evidence_text": "characteristics_evidence",
    }
    view = shown.get(table, table.removesuffix("_record"))
    _, from_copies = compare(bundles["copied"], changed)
    _, from_records = compare(bundles["shared"], changed)
    assert {item.table for item in from_copies} == {view}
    assert {item.table for item in from_records} >= {table, view}


def test_the_comparison_reads_a_column_added_later(
    bundles: dict[str, Path], tmp_path: Path
) -> None:
    for name, value in (("before", "served"), ("after", "changed")):
        bundle = shutil.copytree(bundles["shared"], tmp_path / name)
        (bundle / DATABASE_NAME).chmod(0o600)
        with closing(sqlite3.connect(bundle / DATABASE_NAME)) as connection:
            _ = connection.execute(
                f"ALTER TABLE jgp_member_record ADD COLUMN probe TEXT DEFAULT '{value}'"
            )
            connection.commit()
    _, differences = compare(tmp_path / "before", tmp_path / "after")
    assert {item.table for item in differences} == {"jgp_member_record"}


def _requests(connection: sqlite3.Connection) -> Iterator[Request]:
    """The pages and answers about every code, group and list on each day."""
    codes = _all(connection, "SELECT DISTINCT system, code FROM directional_member")
    pages = {"icd9-pl": "icd-9", "icd10-pl": "icd-10"}
    release = {"icd9-pl": "icd9-czs-synthetic-v1", "icd10-pl": "icd10-synthetic-v1"}
    groups = _all(connection, "SELECT DISTINCT code FROM characteristics_group")
    positions = _all(connection, "SELECT DISTINCT position FROM group_scope")
    for day in (*DAYS, "2026-12-01"):
        for system, code in cast("list[tuple[str, str]]", codes):
            concept = f"/api/v1/concepts/{system}/{release[system]}/{code}/jgp/{day}"
            page = f"/slowniki/{pages[system]}/{code}/jgp/{day}"
            yield concept, None
            yield page, None
            for catalog in ("1a", "1ae"):
                yield f"{concept}/{catalog}/pages/1", None
                yield f"{page}/{catalog}/1", None
        for (name,) in groups:
            yield f"/api/v1/jgp/{day}/groups/{name}", None
            yield f"/jgp/{day}/{name}", None
        for catalog in ("1a", "1ae"):
            yield f"/api/v1/jgp/{day}/sections/{catalog}/1", None
            for identity in range(1, 11):
                yield f"/api/v1/jgp/{day}/lists/{catalog}/{identity}/pages/1", None
                yield f"/jgp/{day}/listy/{catalog}/{identity}/1", None
        yield f"/api/v1/jgp/{day}/sections", None
        yield f"/jgp/{day}", None
        for (position,) in positions:
            yield f"/jgp/{day}/zakres/{position}", None
        for system, query in (("icd10-pl", "E11"), ("icd9-pl", "A01")):
            body: dict[str, object] = {
                "system": system,
                "query": query,
                "release_id": release[system],
                "service_date": day,
            }
            yield "/api/v1/search", body
        for diagnosis in ("G60.4", "A37.0", "E11.2"):
            encounter = grouping_body()
            facts = cast(dict[str, object], encounter["encounter"])
            principal = {"code": diagnosis, "hospitalization_level": True}
            moved = cast(
                object,
                json.loads(
                    json.dumps({**facts, "principal_diagnosis": principal})
                    .replace("2026-10-01", day)
                    .replace("2026-10-05", day)
                    .replace("2026-10-02", day)
                ),
            )
            encounter |= {"service_date": day, "reporting_month": f"{day[:7]}-01"}
            yield "/api/v1/group", encounter | {"encounter": moved}
    acts = {act.name: (f"catalog-{act.name}", act.valid_from) for act in ACTS}
    for before, after in (("act-46", "act-74"), ("act-74", "act-102")):
        (old, start), (new, end) = acts[before], acts[after]
        path = f"/jgp/porownaj/DATASET/{start}/{old}/{end}/{new}"
        yield f"{path}/wszystkie/wszystkie", None
        yield f"{path}/wszystkie/A01", None


def _answers(bundle: Path, requests: list[Request]) -> list[tuple[str, int, str]]:
    manifest = read_artifact_manifest(bundle)
    answers: list[tuple[str, int, str]] = []
    # Why: the grouper admits a few requests a minute, so each gets its own site.
    grouped = [item for item in requests if item[0] == "/api/v1/group"]
    others = [item for item in requests if item[0] != "/api/v1/group"]
    batches = [others, *(grouped[at : at + 3] for at in range(0, len(grouped), 3))]
    for batch in batches:
        with TestClient(create_app(bundle)) as client:
            identity = cast(str, client.get("/api/v1/releases").json()["dataset_id"])
            for path, body in batch:
                target = path.replace("DATASET", identity)
                answer = (
                    client.get(target) if body is None else client.post(path, json=body)
                )
                text = answer.text.replace(manifest.database_sha256, "database")
                answers.append(
                    (path, answer.status_code, text.replace(identity, "dataset"))
                )
    return answers


def test_both_formats_give_the_same_answers_about_groups(
    bundles: dict[str, Path], connections: dict[str, sqlite3.Connection]
) -> None:
    requests = list(_requests(connections["copied"]))
    copied = _answers(bundles["copied"], requests)
    shared = _answers(bundles["shared"], requests)
    kinds = {
        "/api/v1/concepts/": "jgp",
        "/slowniki/": "DL01",
        "/api/v1/jgp/2026-07-10/groups/": "DL01 Synthetic group",
        "/api/v1/jgp/2026-07-10/lists/": "A37.0",
        "/api/v1/jgp/2026-07-10/sections/": "DL01",
        "/jgp/2026-07-10/": "DL01",
        "/jgp/porownaj/": "A01",
        "/api/v1/group": "DL01",
        "/api/v1/search": "group",
    }
    for start, text in kinds.items():
        assert [
            path
            for path, status, answer in copied
            if path.startswith(start) and status == 200 and text in answer
        ], start
    assert shared == copied


READS: dict[str, Callable[[sqlite3.Connection, str, Catalog], object]] = {
    "graph": load_graph,
    "defining": name_search._defining,  # pyright: ignore[reportPrivateUsage]
    "lists": lambda connection, release, _: name_search._lists(  # pyright: ignore[reportPrivateUsage]
        connection, release
    ),
    "names": lambda connection, release, _: name_search.catalog_groups(
        connection, f"catalog-{release}"
    ),
    "counts": lambda connection, release, catalog: search_jgp._counts(  # pyright: ignore[reportPrivateUsage]
        connection, json.dumps([{"release": release, "catalog": catalog}]), "icd10-pl"
    ),
}


@pytest.mark.parametrize("read", READS)
def test_every_act_reads_as_it_did_from_its_own_copy(
    connections: dict[str, sqlite3.Connection], read: str
) -> None:
    for release, catalog in CONTEXTS:
        expected = READS[read](connections["copied"], release, catalog)
        if (read, catalog) != ("defining", "1ae"):
            assert expected
        assert READS[read](connections["shared"], release, catalog) == expected


def test_base_points_are_those_of_the_row_on_its_own_sheet(
    connections: dict[str, sqlite3.Connection],
) -> None:
    """The first rows of attachments 1a and 1ae have one number and other points."""
    expected = {"A01": 20100, "B02": None, "D52": 20300, "AU01": 20000}
    for connection in connections.values():
        ruleset = resolve_ruleset(connection, date(2026, 7, 10), date(2026, 7, 23))
        named = name_search.catalog_groups(connection, "catalog-act-74")
        read = (
            {item.code: item.hospitalization for item in named},
            {
                item["code"]: item["hospitalization_hundredths"]
                for item in catalog_index(connection, ruleset, None)
            },
            {
                item["code"]: item["hospitalization_hundredths"]
                for catalog in ("1a", "1ae")
                for item in cast(
                    list[dict[str, object]],
                    catalog_section(connection, ruleset, catalog, 1)["groups"],
                )
            },
        )
        for points in read:
            assert {code: points[code] for code in expected} == expected


def _listed(
    connection: sqlite3.Connection, code: str, wanted: str, service: str, known: str
) -> bool:
    """Whether the act that governs the service, as known then, lists the code."""
    try:
        release = resolve_characteristics(
            connection, "1a", date.fromisoformat(service), date.fromisoformat(known)
        )
    except NoRulesetForDate:
        return False
    return bool(
        _all(
            connection,
            """SELECT 1 FROM search_jgp_member WHERE release_id = ? AND catalog = '1a'
            AND system = 'icd10-pl' AND code = ? AND group_code = ?""",
            (release, code, wanted),
        )
    )


@pytest.mark.parametrize(
    ("service", "known", "listed"),
    [
        ("2026-07-10", "2026-07-15", False),
        ("2026-07-10", "2026-07-22", False),
        ("2026-07-10", "2026-07-23", True),
        ("2026-06-10", "2026-12-01", False),
        ("2026-07-01", "2026-12-01", True),
    ],
    ids=["unpublished", "day-before", "published", "before-it-applies", "first-day"],
)
def test_a_membership_counts_from_its_publication_and_its_validity(
    connections: dict[str, sqlite3.Connection], service: str, known: str, listed: bool
) -> None:
    for connection in connections.values():
        assert _listed(connection, "A37.0", "DL01", service, known) is listed
        # Why: a "No" means something only beside a code that both acts list.
        assert _listed(connection, "M00", "DL01", service, known)
    assert (
        _all(
            connections["shared"],
            """SELECT introduced_by FROM jgp_membership
        WHERE catalog = '1a' AND system = 'icd10-pl' AND code = 'A37.0'
          AND group_code = 'DL01' AND published_on <= ? AND valid_from <= ?""",
            (known, service),
        )
        == [("act-74",)] * listed
    )


def test_a_membership_ends_and_a_returning_one_starts_again(
    connections: dict[str, sqlite3.Connection],
) -> None:
    assert _all(
        connections["shared"],
        """SELECT introduced_by, published_on, valid_from, ended_by, ended_on, valid_to
        FROM jgp_membership WHERE code = 'E11.2' AND group_code = 'DL01'
        ORDER BY published_on""",
    ) == [
        ("act-46", "2026-04-30", "2026-05-01", "act-74", "2026-07-23", "2026-07-01"),
        ("act-102", "2026-09-23", "2026-07-01", None, None, None),
    ]


def test_the_change_view_lists_what_each_act_did(
    connections: dict[str, sqlite3.Connection],
) -> None:
    changes = _all(
        connections["shared"],
        """SELECT release_id, catalog, fact, change, subject FROM jgp_change
        WHERE release_id IS NOT 'act-46' OR fact = 'group'
        ORDER BY release_id DESC, catalog, fact, change, subject""",
    )
    listed = '["{}-pl","{}","{}",1]'
    member = '["{}-pl","{}","{}"]'
    general = listed.format("icd10", "Lista Ogólna", "Lista Ogólna")
    b02 = [
        member.format("icd10", "E11.0", "B02"),
        member.format("icd9", "00.00001", "B02"),
        member.format("icd9", "00.36", "B02"),
    ]
    assert changes == [
        ("act-74", "1a", "group", "ended", "N09"),
        ("act-74", "1a", "group", "introduced", "B02"),
        ("act-74", "1a", "list", "changed", listed.format("icd10", "DL01", "DL01")),
        ("act-74", "1a", "list", "ended", listed.format("icd10", "N09", "N09")),
        ("act-74", "1a", "list", "introduced", listed.format("icd10", "B02", "B02")),
        ("act-74", "1a", "list", "introduced", listed.format("icd9", "B02", "B02")),
        *(
            ("act-74", "1a", "membership", "ended", member.format("icd10", *pair))
            for pair in (("E11.2", "DL01"), ("U99.9", "N09"))
        ),
        (
            "act-74",
            "1a",
            "membership",
            "introduced",
            member.format("icd10", "A37.0", "DL01"),
        ),
        *(("act-74", "1a", "membership", "introduced", subject) for subject in b02),
        ("act-74", "1ae", "group", "introduced", "AU01"),
        ("act-74", "1ae", "list", "introduced", general),
        (
            "act-74",
            "1ae",
            "membership",
            "introduced",
            member.format("icd10", "G60.4", "AU01"),
        ),
        *(
            ("act-46", "1a", "group", "introduced", code)
            for code in ("A01", "D52", "DL01", "N09")
        ),
        ("act-102", "1a", "group", "changed", "A01"),
        ("act-102", "1a", "list", "changed", listed.format("icd10", "DL01", "DL01")),
        (
            "act-102",
            "1a",
            "membership",
            "introduced",
            member.format("icd10", "E11.2", "DL01"),
        ),
        ("act-102", "1ae", "list", "changed", general),
        (
            "act-102",
            "1ae",
            "membership",
            "introduced",
            member.format("icd10", "E11.2", "AU01"),
        ),
    ]


def test_a_change_shows_the_codes_and_marks_a_list_now_has(
    connections: dict[str, sqlite3.Connection],
) -> None:
    values = _all(
        connections["shared"],
        """SELECT release_id, value FROM jgp_change WHERE fact = 'list'
        AND subject = '["icd10-pl","DL01","DL01",1]' ORDER BY release_id DESC""",
    )
    assert [(name, json.loads(cast(str, value))) for name, value in values] == [
        ("act-74", ["A37.0", 'M00 ["*"]']),
        ("act-46", ["E11.2", 'M00 ["*"]']),
        ("act-102", ["A37.0", "E11.2", 'M00 ["**"]']),
    ]
    texts = _all(
        connections["shared"],
        """SELECT value FROM jgp_change
        WHERE release_id = 'act-102' AND fact = 'group' AND subject = 'A01'""",
    )
    [shown] = [cast(list[str], json.loads(cast(str, value))) for (value,) in texts]
    assert shown[0] == "A01 Synthetic group"
    assert shown[2] == "Unreviewed allocation requirement"


FAULTS = {
    "member-added": (
        """INSERT INTO jgp_member_record SELECT line, from_version, to_version, procedure,
        code, 'A01' FROM jgp_member_record WHERE code = 'A37.0'""",
        "jgp_member_record",
    ),
    "member-ends-late": (
        """UPDATE jgp_member_record SET to_version = 3
        WHERE from_version = 1 AND to_version = 2 AND code = 'E11.2'""",
        "jgp_member_record",
    ),
    "member-split": (
        """INSERT INTO jgp_member_record SELECT line, 2, to_version, procedure, code,
        group_code FROM jgp_member_record WHERE from_version = 1 AND to_version = 1000000
        AND code = 'M00'""",
        "jgp_member_record",
    ),
    "count-altered": (
        "UPDATE jgp_count_record SET group_count = group_count + 1 WHERE code = 'M00'",
        "jgp_count_record",
    ),
    "life-missing": ("DELETE FROM jgp_life WHERE from_version = 3", "jgp_life"),
    "life-of-no-record": ("INSERT INTO jgp_life VALUES (2, 1, 2)", "jgp_life"),
    "procedure-lost": (
        "DELETE FROM group_procedure_set WHERE code = '00.36'",
        "group_procedure_set",
    ),
    "procedure-added": (
        """INSERT INTO group_procedure_set SELECT DISTINCT set_id, '99.99'
        FROM group_procedure_set""",
        "group_procedure_set",
    ),
    "group-without-procedures": (
        "DELETE FROM group_procedure_record WHERE group_code = 'B02'",
        "group_procedure_record",
    ),
    "group-of-another-set": (
        """UPDATE group_procedure_record SET set_id = (SELECT set_id
        FROM group_procedure_record WHERE group_code = 'B02')
        WHERE sheet_id = 1 AND group_code = 'DL01'""",
        "group_procedure_record",
    ),
    "act-number-skipped": (
        """UPDATE characteristics_sheet SET version = version + 1
        WHERE line = 1 AND version = 3""",
        "characteristics_sheet",
    ),
    "list-without-act": (
        "INSERT INTO list_content VALUES (99, 1, 'A37.0', '[]')",
        "list_content",
    ),
    "list-without-codes": (
        "UPDATE directional_list_record SET content_id = 99 WHERE sheet_id = 1 AND id = 1",
        "directional_list_record",
    ),
    "text-without-row": (
        "INSERT INTO evidence_text VALUES (999, 'Unused')",
        "evidence_text",
    ),
    "code-cited-twice": (
        """INSERT INTO selector_code_record SELECT list.sheet_id, list.system,
        content.code, list.marker_row + content.distance
        FROM directional_list_record AS list
        JOIN list_content AS content ON content.content_id = list.content_id
        WHERE content.code = 'A37.0' LIMIT 1""",
        "selector_code_record",
    ),
}


@pytest.fixture
def altered(bundles: dict[str, Path], tmp_path: Path) -> Iterator[sqlite3.Connection]:
    database = shutil.copy(bundles["shared"] / DATABASE_NAME, tmp_path)
    Path(database).chmod(0o600)
    with closing(sqlite3.connect(database)) as connection:
        yield connection


@pytest.mark.parametrize("fault", FAULTS)
def test_the_build_refuses_an_act_at_fault(
    bundles: dict[str, Path], altered: sqlite3.Connection, fault: str
) -> None:
    manifest = read_artifact_manifest(bundles["shared"]).dataset
    statement, table = FAULTS[fault]
    validate_shared_records(altered, manifest)
    assert altered.execute(statement).rowcount > 0
    with pytest.raises(ArtifactError, match=f"inconsistent: {table}$"):
        validate_shared_records(altered, manifest)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE main.evidence_record SET section = 'Z' WHERE row = 4",
        """INSERT INTO main.evidence_record SELECT sheet_id, 49999, section, context,
        text_id, category FROM main.evidence_record WHERE row = 4""",
    ],
    ids=["changed", "added"],
)
def test_an_act_the_records_do_not_reproduce_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, statement: str
) -> None:
    run = record_staging.run_statements

    def lossy(connection: sqlite3.Connection, path: str) -> None:
        run(connection, path)
        if path.endswith("share_sheets.sql"):
            assert connection.execute(statement).rowcount > 0

    monkeypatch.setattr("minos.store.shared_conditions.run_statements", lossy)
    with pytest.raises(ArtifactError, match="an act: characteristics_evidence"):
        _ = build_acts(tmp_path, acts_dataset(tmp_path), "shared")


@pytest.mark.parametrize("cited", ["system = 'icd9-pl'", "code = 'X99'"])
def test_a_row_of_a_list_may_also_name_another_code(
    bundles: dict[str, Path], altered: sqlite3.Connection, cited: str
) -> None:
    manifest = read_artifact_manifest(bundles["shared"]).dataset
    _ = altered.execute(FAULTS["code-cited-twice"][0])
    assert altered.execute(
        f"""UPDATE selector_code_record SET {cited}
        WHERE code = 'A37.0' AND system = 'icd10-pl'"""
    ).rowcount
    validate_shared_records(altered, manifest)


def test_a_record_that_still_applies_is_open_in_both_attachments(
    connections: dict[str, sqlite3.Connection],
) -> None:
    assert _all(
        connections["shared"],
        """SELECT line, max(to_version) FROM jgp_member_record GROUP BY line""",
    ) == [(1, 1_000_000), (2, 1_000_000)]


def test_groups_share_a_set_only_when_they_list_the_same_procedures(
    altered: sqlite3.Connection,
) -> None:
    for table in (
        "jgp_member_record",
        "jgp_count_record",
        "jgp_life",
        "group_procedure_set",
        "group_procedure_record",
    ):
        _ = altered.execute(f"DELETE FROM {table}")
    build_membership_records(
        altered,
        """WITH listed(line, version, procedure, code, group_code) AS (VALUES
            (1, 1, 1, '00.2', 'A01'), (1, 1, 1, '00.1', 'A01'),
            (1, 1, 1, '00.1', 'DL01'), (1, 1, 1, '00.2', 'DL01'),
            (1, 2, 1, '00.1', 'A01'), (1, 2, 0, '00.2', 'A01'),
            (2, 1, 1, '00.3', 'A01'), (1, 1, 0, '00.1', 'N09'))
        SELECT * FROM listed""",
    )
    owned = _all(
        altered,
        """SELECT sheet.line, sheet.version, record.group_code, record.set_id,
            (SELECT group_concat(code, ' ') FROM group_procedure_set AS listed
             WHERE listed.set_id = record.set_id)
        FROM group_procedure_record AS record
        JOIN characteristics_sheet AS sheet ON sheet.id = record.sheet_id
        ORDER BY 1, 2, 3""",
    )
    assert owned == [
        (1, 1, "A01", 1, "00.1 00.2"),
        (1, 1, "DL01", 1, "00.1 00.2"),
        (1, 2, "A01", 2, "00.1"),
        (2, 1, "A01", 3, "00.3"),
    ]
    assert _all(altered, "SELECT count(*) FROM group_procedure_set") == [(4,)]


def test_lists_share_a_content_only_when_codes_places_and_marks_agree() -> None:
    with closing(sqlite3.connect(":memory:")) as connection:
        _ = connection.executescript(
            """CREATE TEMP TABLE directional_list (catalog, id, marker_row);
            INSERT INTO directional_list VALUES
                ('1a', 1, 10), ('1a', 2, 40), ('1a', 3, 60), ('1a', 4, 80), ('1a', 5, 90);
            CREATE TEMP TABLE directional_member (catalog, list_id, row, code, marks_json);
            INSERT INTO directional_member VALUES
                ('1a', 1, 11, 'A37.0', '[]'), ('1a', 2, 41, 'A37.0', '[]'),
                ('1a', 3, 62, 'A37.0', '[]'), ('1a', 4, 81, 'A37.0', '["*"]'),
                ('1a', 5, 91, 'M00', '[]');"""
        )
        with shared_conditions.known_conditions(connection):
            shared_conditions._name_contents(connection)  # pyright: ignore[reportPrivateUsage]
            named = _all(
                connection, "SELECT list_id, content_id, added FROM staged_content"
            )
    assert [added for _, _, added in named] == [1, 0, 1, 1, 1]
    contents = [content for _, content, _ in named]
    assert contents[0] == contents[1]
    assert len(set(contents)) == 4


@pytest.mark.parametrize(
    ("payload", "selectors", "context", "expected"),
    [
        ({"selector_id": 1}, {1: {"list_ids": [1]}}, "Wspólna", ["K01.0"]),
        (
            {"selector_ids": [1, 2]},
            {1: {"list_ids": [1]}, 2: {"list_ids": [2]}},
            "Wspólna",
            ["K01.0", "K02.0"],
        ),
        (
            {"occurrence_sets": [[1], [2]]},
            {1: {"list_ids": [1]}, 2: {"list_ids": [2]}},
            "Wspólna",
            ["K01.0", "K02.0"],
        ),
        (
            {"selector_id": 1},
            {1: {"selector_ids": [2]}, 2: {"selector_ids": [3]}, 3: {"list_ids": [2]}},
            "Wspólna",
            ["K02.0"],
        ),
        ({}, {}, "DL01", ["K01.0"]),
        ({}, {}, " DL01 ", ["K01.0"]),
        ({}, {1: {"list_ids": [1]}}, "Wspólna", []),
    ],
    ids=["one", "several", "sets", "nested", "own", "own-spaced", "unused"],
)
def test_a_group_lists_the_codes_that_its_conditions_reach(
    altered: sqlite3.Connection,
    payload: dict[str, object],
    selectors: dict[int, dict[str, object]],
    context: str,
    expected: list[str],
) -> None:
    for table in ("group_condition", "condition_selector", "directional_list"):
        _ = altered.execute(f"DELETE FROM {table}_record")
    _ = altered.execute("DELETE FROM list_content")
    _ = altered.execute(
        """INSERT INTO group_condition_record
        VALUES (1, 1, 1, 'DL01', 'diagnosis_presence', 'proposed', ?)""",
        (json.dumps({"payload": payload}),),
    )
    for identity, body in selectors.items():
        _ = altered.execute(
            "INSERT INTO condition_selector_record VALUES (1, ?, ?)",
            (identity, json.dumps({"body": body})),
        )
    for identity, place in ((1, context), (2, "Inna")):
        _ = altered.execute(
            """INSERT INTO directional_list_record
            VALUES (1, ?, 'x', 'icd10-pl', ?, 4, '[]', ?)""",
            (identity, place, identity),
        )
        _ = altered.execute(
            "INSERT INTO list_content VALUES (?, 1, ?, '[]')",
            (identity, f"K0{identity}.0"),
        )
    query = reference_sql("queries/act_memberships.sql")
    assert sorted(_all(altered, query)) == [
        (1, 1, 0, code, "DL01") for code in expected
    ]


def test_the_review_summary_counts_the_same_evidence(
    bundles: dict[str, Path], tmp_path: Path
) -> None:
    manifest = read_artifact_manifest(bundles["copied"]).dataset
    database = Path(shutil.copy(bundles["copied"] / DATABASE_NAME, tmp_path))
    database.chmod(0o600)
    with closing(sqlite3.connect(database)) as connection:
        # Why: one text can be a code of both dictionaries, with evidence of its own.
        for table, rest in (
            (
                "characteristics_code",
                "reference_release_id, NULL, 'not_in_reference'",
            ),
            ("characteristics_code_evidence", "row"),
        ):
            assert connection.execute(
                f"""INSERT INTO {table} SELECT release_id, catalog, 'icd9-pl', code, {rest}
                FROM {table} WHERE code = 'G60.4' AND system = 'icd10-pl'"""
            ).rowcount
        connection.commit()
        codes = _all(
            connection,
            """SELECT release_id, catalog, system, correspondence, code
            FROM characteristics_code""",
        )
        cited = Counter(
            _all(
                connection,
                """SELECT release_id, catalog, system, code
                FROM characteristics_code_evidence""",
            )
        )
    distinct = Counter(row[:4] for row in codes)
    edges: Counter[tuple[object, ...]] = Counter()
    for row in codes:
        edges[row[:4]] += cited[*row[:3], row[4]]
    assert [
        line
        for line in conditions_reconciliation_lines(database, manifest)
        if "evidence edges" in line
    ] == [
        " / ".join(map(str, key))
        + f": {count} distinct codes; {edges[key]} code/cell evidence edges"
        for key, count in sorted(distinct.items(), key=str)
    ]
    copied, shared = (
        conditions_reconciliation_lines(
            bundles[name] / DATABASE_NAME, read_artifact_manifest(bundles[name]).dataset
        )
        for name in ("copied", "shared")
    )
    assert shared == copied


def test_two_acts_compare_the_same_in_both_formats(bundles: dict[str, Path]) -> None:
    for pair in (
        ("conditions:act-46:act-74",),
        ("conditions:act-74:act-102",),
        ("catalog:catalog-act-46:catalog-act-74",),
    ):
        copied, shared, mixed = (
            compare_bundles(bundles[old], bundles[new], pair).changes
            for old, new in (
                ("copied", "copied"),
                ("shared", "shared"),
                ("copied", "shared"),
            )
        )
        assert copied
        assert copied == shared == mixed


def _repeated(kind: str) -> tuple[Act, ...]:
    """Eight equal acts, or each adds a code to one list or replaces most procedures."""
    acts: list[Act] = []
    extra = [f"K{number:02}.0" for number in range(8)]
    for number in range(8):
        added = extra[: number + 1] if kind == "changed" else ()
        turn = number if kind == "replaced" else 0
        groups = [
            group(
                f"G{place:02}",
                icd9=(
                    "00.00001",
                    *(f"{place + 10}.{turn * 5 + item:02}" for item in range(1, 6)),
                ),
                icd10=("E11.0", "M00", *(added if place == 5 else ())),
            )
            for place in range(30)
        ]
        lines = tuple(line for item in groups for line in item)
        act = Act(
            f"act-{number + 1}",
            f"2026-0{number + 1}-02",
            f"2026-0{number + 1}-01",
            (*lines, *GENERAL),
            WARD,
        )
        acts.append(act)
    return tuple(acts)


def _costs(bundle: Path, release: str, day: str) -> dict[str, tuple[int, object]]:
    """Operations and rows of every read that a page, search or grouping makes."""
    count = [0]
    service = date.fromisoformat(day)

    class Counted(sqlite3.Connection):
        @override
        def set_progress_handler(
            self, progress_handler: Callable[[], int | None] | None, n: int
        ) -> None:
            # Why: a budget would replace the handler that counts here.
            return

    def step() -> int:
        count[0] += 1
        return 0

    database = f"file:{bundle / DATABASE_NAME}?mode=ro&immutable=1"
    costs: dict[str, tuple[int, object]] = {}
    with closing(sqlite3.connect(database, uri=True, factory=Counted)) as connection:
        ruleset = resolve_ruleset(connection, service, None)
        source = json.dumps([{"release": release, "catalog": "1a"}])
        cache = BundleCache()
        reads: dict[str, Callable[[], object]] = {
            "group": lambda: group_conditions(connection, "1a", "G05", service),
            "list": lambda: list_members(connection, "1a", 12, service),
            "code": lambda: code_memberships(
                connection, "icd10-pl", "M00", "1a", service, cache=cache
            ),
            "code-uncached": lambda: code_memberships(
                connection, "icd10-pl", "M00", "1a", service
            ),
            "counts": lambda: search_jgp._counts(  # pyright: ignore[reportPrivateUsage]
                connection, source, "icd10-pl"
            ),
            "shared": lambda: shared_procedures(
                connection, "M00", service, "icd10-synthetic-v1"
            ),
            "lists": lambda: name_search._lists(connection, release),  # pyright: ignore[reportPrivateUsage]
            "graph": lambda: load_graph(connection, release, "1a"),
            "index": lambda: catalog_index(connection, ruleset, 9),
            "section": lambda: catalog_section(connection, ruleset, "1a", 1),
            "names": lambda: name_search.catalog_groups(
                connection, f"catalog-{release}"
            ),
        }
        _ = reads["code"]()
        sqlite3.Connection.set_progress_handler(connection, step, 1)
        for name, read in reads.items():
            count[0] = 0
            answer = read()
            costs[name] = count[0], answer
    return costs


@pytest.fixture(scope="module", params=["repeated", "changed", "replaced"])
def eight(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Path]:
    acts = _repeated(cast(str, request.param))
    root = tmp_path_factory.mktemp("eight-acts")
    beside = acts_dataset(root, acts)
    built = {
        "eight": build_acts(root, beside, "shared"),
        "eight-copied": build_acts(root, beside, None),
    }
    for act in (acts[0], acts[4], acts[7]):
        alone = tmp_path_factory.mktemp(act.name)
        built[act.name] = build_acts(alone, acts_dataset(alone, (act,)), "shared")
    return built


@pytest.mark.parametrize("number", [1, 5, 8])
def test_a_read_costs_the_same_beside_seven_other_acts(
    eight: dict[str, Path], number: int
) -> None:
    release, day = f"act-{number}", f"2026-0{number}-15"
    beside = _costs(eight["eight"], release, day)
    alone = _costs(eight[release], release, day)
    copied = _costs(eight["eight-copied"], release, day)
    for name, (_, answer) in beside.items():
        assert answer, name
        assert answer == copied[name][1], name
    assert {
        name: (cost, alone[name][0])
        for name, (cost, _) in beside.items()
        # Why: up to eight changed lists and lives take a few more lookups each.
        if cost > alone[name][0] * 1.1 + 600
    } == {}


def test_a_group_costs_the_same_however_many_codes_its_act_lists(
    eight: dict[str, Path], tmp_path: Path
) -> None:
    bundle = shutil.copytree(eight["act-8"], tmp_path / "wide")
    before = _costs(bundle, "act-8", "2026-08-15")["group"]
    (bundle / DATABASE_NAME).chmod(0o600)
    with closing(sqlite3.connect(bundle / DATABASE_NAME)) as connection:
        _ = connection.execute(
            """INSERT INTO evidence_record
            SELECT sheet_id, 10000 + value, section, context, text_id, category
            FROM evidence_record, json_each(?) WHERE sheet_id = 1 AND row = (
                SELECT min(row) FROM evidence_record
                WHERE sheet_id = 1 AND category = 'member')""",
            (json.dumps(list(range(5000))),),
        )
        # Why: the build ends with this, and SQLite plans the read from it.
        _ = connection.execute("ANALYZE")
        connection.commit()
    cost, answer = _costs(bundle, "act-8", "2026-08-15")["group"]
    assert answer == before[1]
    assert cost < before[0] * 1.1


@pytest.mark.parametrize("column", ["line", "from_version", "to_version"])
@pytest.mark.parametrize("view", ["search_jgp_member", "search_jgp_count"])
def test_a_view_seeks_the_records_of_a_life_by_their_whole_key(
    altered: sqlite3.Connection, view: str, column: str
) -> None:
    [(sql,)] = _all(altered, "SELECT sql FROM sqlite_schema WHERE name = ?", (view,))
    bounded = cast(str, sql).replace(f"+life.{column}", f"life.{column}")
    _ = altered.execute(bounded.replace(f"VIEW {view}", "TEMP VIEW bounded"))

    def cost(name: str) -> int:
        count = 0

        def step() -> int:
            nonlocal count
            count += 1
            return 0

        altered.set_progress_handler(step, 1)
        rows = _all(
            altered,
            f"SELECT * FROM {name} WHERE release_id = 'act-102' AND catalog = '1a'",
        )
        altered.set_progress_handler(None, 1)
        assert rows
        return count

    assert cost(view) < cost("bounded")


@pytest.mark.parametrize("eight", ["repeated", "changed"], indirect=True)
def test_an_act_with_one_changed_list_adds_little(eight: dict[str, Path]) -> None:
    with closing(sqlite3.connect(eight["eight"] / DATABASE_NAME)) as connection:
        [counts] = _all(
            connection,
            """SELECT (SELECT count(*) FROM jgp_member_record WHERE from_version = 1),
            (SELECT count(*) FROM jgp_member_record WHERE from_version > 1),
            (SELECT count(*) FROM jgp_change WHERE fact = 'list' AND change = 'changed'),
            (SELECT count(*) FROM search_jgp_member)""",
        )
    first, later, changed, shown = cast("tuple[int, int, int, int]", counts)
    assert later in (0, 7)
    assert changed == later
    # Why: the second act's code shows in seven acts, the last act's in one.
    assert shown == 8 * first + sum(range(later + 1))
