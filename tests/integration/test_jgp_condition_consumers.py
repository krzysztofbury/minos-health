import json
import re
import shutil
import sqlite3
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from fastapi.testclient import TestClient

from minos.domain import jgp_conditions as c
from minos.domain.jgp_ruleset import NoRulesetForDate
from minos.domain.search import SearchInputError
from minos.http.app import create_app
from minos.http.jgp_condition_pages import code_link, membership_panel
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_condition_reference import (
    Catalog,
    code_memberships,
    group_conditions,
    list_members,
    named_lists,
)
from minos.store.reference import open_reference_bundle
from tests.fixtures.jgp_catalog import catalog_workbook, default_sheets, stage_catalog
from tests.fixtures.jgp_conditions import manifest as source_manifest
from tests.fixtures.jgp_conditions import workbook
from tests.fixtures.records import freeze_views
from tests.integration.test_jgp_conditions_reference import conditions_manifest
from tests.integration.test_reference_pages import (
    assert_designed_not_found,
    recorded_path,
)

if TYPE_CHECKING:
    from openpyxl.worksheet.worksheet import Worksheet


UNINTERPRETED_ROWS = (
    ("X", "X01", "X01 Synthetic group naming lists"),
    # A01 exists in both systems; the clause asks for the diagnosis list.
    ("X", "X01", "Unreviewed: patrz list rozpoznań A01 lub K06.8"),
    ("X", "X02", "X02 Synthetic group printing a list"),
    ("X", "X02", "Unreviewed allocation"),
    ("X", "X02", "ICD-10"),
    ("X", "X02", "E11.0 Printed list member"),
)


UNNAMED_CLAUSE = (
    "wymagane wskazanie procedury z listy procedur A01"
    " oraz rozpoznania współistniejącego z poniższej listy"
)


def consumer_bundle(
    root: Path,
    *,
    unsupported: bool = False,
    long_list: bool = False,
    title_only: bool = False,
    many_groups: bool = False,
    uninterpreted_groups: bool = False,
    unnamed_list: bool = False,
) -> Path:
    base = conditions_manifest(root)
    characteristics = base.characteristics[0]
    edited = (
        unsupported or long_list or title_only or many_groups or uninterpreted_groups
    )
    if edited or unnamed_list:

        def edit(sheet: Worksheet) -> None:
            if sheet.title != "Charakterystyka 1a":
                return
            if unsupported:
                sheet.append(("A", "A01", "Unreviewed allocation requirement"))
            if title_only:
                sheet["C5"] = None
            if unnamed_list:
                # Why: A56 declares its diagnosis list this way, so the reader finds no name for it.
                sheet["C5"] = UNNAMED_CLAUSE
            if uninterpreted_groups:
                for extra in UNINTERPRETED_ROWS:
                    sheet.append(extra)
            if many_groups:
                for number in range(101):
                    code = f"X{number:03}"
                    sheet.append(("X", code, f"{code} Synthetic reverse group"))
                    sheet.append(
                        (
                            "X",
                            code,
                            "wymagane wskazanie rozpoznania zasadniczego z Listy Ogólnej",
                        )
                    )
            if long_list:
                sheet.insert_rows(13, 150)
                for row in range(13, 163):
                    _ = sheet.cell(row, 1, "A")
                    _ = sheet.cell(row, 2, "A01")
                    _ = sheet.cell(row, 3, "E11.0 Duplicate source occurrence")

        content = workbook(edit=edit)
        characteristics = source_manifest(content)
        expected = characteristics.sheets["1a"].model_dump()
        expected["evidence_cells"] += (1 if unsupported else 0) + (
            150 if long_list else 0
        )
        if unsupported:
            expected["conditions"] += 1
            expected["kind_counts"]["unsupported"] = 1
            expected["unsupported_reasons"] = {"unconsumed_source_text": 1}
        if long_list:
            expected["member_occurrences"] += 150
        if title_only:
            expected["conditions"] -= 2
            expected["kind_counts"] = {"program_membership": 2, "unsupported": 1}
            expected["unsupported_reasons"] = {"missing_label": 1}
        if uninterpreted_groups:
            expected["groups"] += 2
            expected["evidence_cells"] += len(UNINTERPRETED_ROWS)
            expected["lists"] += 1
            expected["member_occurrences"] += 1
            expected["unique_members"] += 1
            expected["conditions"] += 2
            expected["kind_counts"]["unsupported"] = 2
            expected["unsupported_reasons"] = {
                "boolean_scope_unreviewed": 1,
                "unconsumed_source_text": 1,
            }
        if many_groups:
            expected["groups"] += 101
            expected["evidence_cells"] += 202
            expected["conditions"] += 101
            expected["kind_counts"]["diagnosis_presence"] += 101
        from minos.ingest.jgp_conditions_manifest import ConditionsExpectation

        characteristics = characteristics.model_copy(
            update={
                "sheets": {
                    **characteristics.sheets,
                    "1a": ConditionsExpectation.model_validate(expected),
                }
            }
        )
        _ = (root / "blobs/sha256" / characteristics.workbook.sha256).write_bytes(
            content
        )
    catalog = stage_catalog(
        root,
        catalog_workbook(default_sheets()),
        release={
            "baw_document_id": 44042,
            "document_url": "https://baw.nfz.gov.pl/NFZ/document/44042/Synthetic",
        },
    )
    data = base.model_dump(mode="json")
    data["characteristics"] = [
        characteristics.model_copy(
            update={
                "catalog_release_id": catalog.release_id,
            }
        ).model_dump(mode="json")
    ]
    data.update(
        catalogs=[catalog.model_dump(mode="json")],
        catalog_knowledge_as_of="2026-10-02",
        catalog_knowledge_evidence="Synthetic consumer review",
    )
    selected = DatasetManifest.model_validate_json(json.dumps(data))
    _ = build_reference_artifact(selected, root, root / "bundle")
    return root / "bundle"


def test_dated_reference_members_keep_duplicates_exact_codes_and_missing_correspondence(
    tmp_path: Path,
) -> None:
    bundle = consumer_bundle(tmp_path)
    with open_reference_bundle(bundle) as (connection, _):
        day = date(2026, 7, 1)
        group = group_conditions(connection, "1a", "A01", day)
        assert group["status"] == "fully_interpreted"
        assert len(cast(list[object], group["nodes"])) == 3
        assert cast(dict[str, object], group["source"])["catalog"] == "1a"
        members = list_members(connection, "1a", 2, day)
        entries = cast(list[dict[str, object]], members["members"])
        assert [(e["code"], e["row"], e["correspondence"]) for e in entries] == [
            ("G60.4", 10, "not_in_reference"),
            ("G60.4", 11, "not_in_reference"),
            ("E11.0", 12, "matched"),
        ]
        reverse = code_memberships(connection, "icd10-pl", "G60.4", "1a", day)
        assert reverse["total"] == 1
        assert [
            (g["code"], g["list_ids"])
            for g in cast(list[dict[str, object]], reverse["groups"])
        ] == [("A01", [2])]
        listed = cast(list[dict[str, object]], reverse["groups"])[0]
        assert (listed["name"], listed["procedural"]) == (
            "Zabiegi wewnątrzczaszkowe *",
            True,
        )
        assert listed["base_values"] == [
            {
                "measure": "hospitalization",
                "unit": "points_hundredths",
                "amount": 1358600,
                "display": "13586.00",
            },
            {"measure": "financed_stay", "unit": "days", "amount": 25, "display": "25"},
            {
                "measure": "extra_stay_day",
                "unit": "points_hundredths",
                "amount": 64100,
                "display": "641.00",
            },
        ]
        assert listed["conditions"] == [
            {
                "text": "wymagane wskazanie procedury z listy procedur A01 oraz"
                + " rozpoznania zasadniczego z listy rozpoznań A01",
                "connector": None,
            }
        ]
        assert code_memberships(connection, "icd10-pl", "G60", "1a", day)["total"] == 0
        assert code_memberships(connection, "icd9-pl", "G60.4", "1a", day)["total"] == 0
        with pytest.raises(NoRulesetForDate):
            _ = group_conditions(connection, "1a", "A01", date(2026, 6, 30))


def test_http_exposes_source_traced_rules_and_dated_list_pages(tmp_path: Path) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        response = client.get("/api/v1/jgp/2026-07-01/groups/A01")
        assert response.status_code == 200
        assert response.json()["conditions"]["status"] == "fully_interpreted"
        page = client.get("/jgp/2026-07-01/A01").text
        assert page.index('class="cond-clause"') < page.index("Struktura warunku")
        assert 'href="/jgp/2026-07-01/listy/1a/' in page.split("Struktura warunku")[0]
        listing = client.get("/api/v1/jgp/2026-07-01/lists/1a/2/pages/1")
        assert listing.status_code == 200
        assert listing.json()["total_occurrences"] == 3
        assert (
            client.get("/api/v1/jgp/2026-07-01/lists/1a/2/pages/2").status_code == 404
        )
        assert (
            client.get("/api/v1/jgp/2026-06-30/lists/1a/2/pages/1").status_code == 404
        )
        assert (
            client.get("/api/v1/jgp/2026-07-01/lists/1a/2/pages/1?x=1").status_code
            == 400
        )


def test_no_page_or_answer_prints_the_label_of_a_list_the_source_leaves_unnamed(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path, unnamed_list=True))) as client:
        group = client.get("/api/v1/jgp/2026-07-01/groups/A01")
        lists = cast(
            list[dict[str, object]],
            cast(dict[str, object], group.json()["conditions"])["lists"],
        )
        [unnamed] = [item["id"] for item in lists if item["label"] == ""]
        assert [item["label"] for item in lists if item["label"]] == ["A01"]
        listing = client.get(f"/api/v1/jgp/2026-07-01/lists/1a/{unnamed}/pages/1")
        assert listing.json()["label"] == ""
        page = client.get("/jgp/2026-07-01/A01").text
        members = client.get(f"/jgp/2026-07-01/listy/1a/{unnamed}/1").text
    href = f'href="/jgp/2026-07-01/listy/1a/{unnamed}/1"'
    assert f"<a {href}>rozpoznania (lista źródłowa)</a>" in page
    assert f"<a {href}>lista źródłowa (3 pozycje źródłowe)</a>" in page
    assert ">procedury A01</a>" in page
    assert "<h1>Lista źródłowa - katalog 1a</h1>" in members
    assert "<title>Lista źródłowa na " in members
    for text in (group.text, listing.text, page, members):
        assert "poniższa lista" not in text


def test_one_unsupported_root_hides_every_structured_rule_but_not_source_membership(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path, unsupported=True))) as client:
        answer = cast(
            dict[str, object],
            client.get("/api/v1/jgp/2026-07-01/groups/A01").json()["conditions"],
        )
        assert answer["status"] == "not_yet_interpreted"
        assert answer["nodes"] == answer["selectors"] == answer["roots"] == []
        assert any(
            "Unreviewed allocation" in cast(str, row["text"])
            for row in cast(list[dict[str, object]], answer["source_text"])
        )
        page = client.get("/jgp/2026-07-01/A01")
        assert page.status_code == 200
        assert "Jeszcze nie zinterpretowano całej grupy" in page.text
        assert 'class="jgp-rules"' not in page.text
        concept = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01")
        assert concept.status_code == 200
        assert 'href="/jgp/2026-07-01/A01"' in concept.text
        assert "jeszcze nie zinterpretowano" in concept.text


def test_uninterpreted_group_links_only_the_lists_it_prints_or_names(
    tmp_path: Path,
) -> None:
    bundle = consumer_bundle(tmp_path, uninterpreted_groups=True)
    with open_reference_bundle(bundle) as (connection, _):

        def lists(code: str) -> list[tuple[object, object]]:
            answer = group_conditions(connection, "1a", code, date(2026, 7, 1))
            assert answer["status"] == "not_yet_interpreted"
            return [
                (item["label"], item["system"])
                for item in cast(list[dict[str, object]], answer["lists"])
            ]

        assert lists("X01") == [("A01", "icd10-pl")]
        assert lists("X02") == [("X02", "icd10-pl")]


def writable_database(root: Path, *, uninterpreted_groups: bool) -> sqlite3.Connection:
    database = root / "scope.db"
    bundle = consumer_bundle(root, uninterpreted_groups=uninterpreted_groups)
    _ = shutil.copy(bundle / "minos.db", database)
    database.chmod(0o600)
    connection = sqlite3.connect(database)
    freeze_views(connection)
    return connection


def linked_labels(connection: sqlite3.Connection, code: str) -> list[object]:
    answer = group_conditions(connection, "1a", code, date(2026, 7, 1))
    return [item["label"] for item in cast(list[dict[str, object]], answer["lists"])]


def test_list_ids_of_another_catalog_or_release_never_reach_a_group(
    tmp_path: Path,
) -> None:
    connection = writable_database(tmp_path, uninterpreted_groups=False)
    (release,) = cast(
        tuple[str],
        connection.execute(
            "SELECT DISTINCT release_id FROM directional_list"
        ).fetchone(),
    )
    (other,) = cast(
        tuple[int],
        connection.execute(
            "SELECT id FROM directional_list WHERE catalog='1a' AND label='Lista Ogólna'"
        ).fetchone(),
    )
    # The same id elsewhere, in the context a scope-free query would pick up.
    for scope in ((release, "1ae"), ("another-release", "1a")):
        _ = connection.execute(
            "DELETE FROM directional_list WHERE release_id=? AND catalog=? AND id=?",
            (*scope, other),
        )
        _ = connection.execute(
            "INSERT INTO directional_list VALUES (?,?,?,'A01','icd9-pl','A01',1,'[]')",
            (*scope, other),
        )
    assert linked_labels(connection, "A01") == ["A01", "A01"]


def test_a_clause_cited_from_another_section_names_nothing(tmp_path: Path) -> None:
    connection = writable_database(tmp_path, uninterpreted_groups=True)
    assert linked_labels(connection, "X01") == ["A01"]
    _ = connection.execute(
        "UPDATE characteristics_evidence SET context='X02'"
        + " WHERE source_text LIKE 'Unreviewed: patrz%'"
    )
    assert linked_labels(connection, "X01") == []
    answer = group_conditions(connection, "1a", "X01", date(2026, 7, 1))
    cited = [
        row
        for row in cast(list[dict[str, object]], answer["source_text"])
        if "patrz" in cast(str, row["text"])
    ]
    assert [row["own"] for row in cited] == [False]


@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        (
            "procedury z listy procedur T02, rozpoznania zasadniczego z listy rozpoznań T07",
            {"icd9-pl:T02", "icd10-pl:T07"},
        ),
        # The noun is the requirement's, wherever the list word sits.
        ("rozpoznania współistniejącego z listy dodatkowej F07a", {"icd10-pl:F07a"}),
        (
            "procedury z listy dodatkowej F07a lub F07b",
            {"icd9-pl:F07a", "icd9-pl:F07b"},
        ),
        (
            "rozpoznania współistniejącego z list dodatkowych T1-T3",
            {"icd10-pl:T1", "icd10-pl:T2", "icd10-pl:T3"},
        ),
        ("z list procedur T08-T10", {"icd9-pl:T08", "icd9-pl:T09", "icd9-pl:T10"}),
        ("list rozpoznań T14-16", {"icd10-pl:T14", "icd10-pl:T15", "icd10-pl:T16"}),
        ("listy procedur: J04A, J04B", {"icd9-pl:J04A", "icd9-pl:J04B"}),
        ("rozpoznania z listy S02", {"icd10-pl:S02"}),
        ("z listy S02", {"icd9-pl:S02", "icd10-pl:S02"}),
        ("rozpoznanie K06.8 lub P27.1", set[str]()),
        ("rozpoznania z listy K06.8", set[str]()),
        ("wiek pacjenta >17 r.ż. oraz czas pobytu A01", set[str]()),
    ],
)
def test_named_lists_reads_the_kind_and_labels_a_clause_names(
    clause: str, expected: set[str]
) -> None:
    assert named_lists(clause) == expected


def test_list_pagination_is_physical_and_missing_dictionary_codes_are_not_links(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path, long_list=True))) as client:
        first = cast(
            dict[str, object],
            client.get("/api/v1/jgp/2026-07-01/lists/1a/2/pages/1").json(),
        )
        second = cast(
            dict[str, object],
            client.get("/api/v1/jgp/2026-07-01/lists/1a/2/pages/2").json(),
        )
        assert first["total_occurrences"] == 153
        first_members = cast(list[dict[str, object]], first["members"])
        second_members = cast(list[dict[str, object]], second["members"])
        assert len(first_members) == 100 and len(second_members) == 53
        assert cast(int, first_members[-1]["row"]) < cast(int, second_members[0]["row"])
        page = client.get("/jgp/2026-07-01/listy/1a/2/1")
        assert page.status_code == 200
        assert 'href="/slowniki/icd-10/G60.4' not in page.text
        assert 'href="/slowniki/icd-10/E11.0/jgp/2026-07-01"' in page.text
        assert 'href="/jgp/2026-07-01/listy/1a/2/2"' in page.text
        assert client.get("/jgp/2026-07-01/listy/1a/2/3").status_code == 404


def test_conditions_only_group_has_no_invented_product_or_points(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        answer = client.get("/api/v1/jgp/2026-07-01/groups/N09")
        assert answer.status_code == 200
        assert answer.json()["group"]["product_code"] is None
        assert answer.json()["base_values"] == []
        page = client.get("/jgp/2026-07-01/N09")
        assert page.status_code == 200
        assert "bez wiersza katalogu na ten dzień" in page.text
        assert "Nie oznacza to wartości zero" in page.text


def test_group_without_requirement_text_stays_uninterpreted_in_reverse_membership(
    tmp_path: Path,
) -> None:
    bundle = consumer_bundle(tmp_path, title_only=True)
    with open_reference_bundle(bundle) as (connection, _):
        day = date(2026, 7, 1)
        assert (
            group_conditions(connection, "1a", "A01", day)["status"]
            == "not_yet_interpreted"
        )
        reverse = code_memberships(connection, "icd10-pl", "E11.0", "1a", day)
        assert reverse["total"] == 1
        assert (
            cast(list[dict[str, object]], reverse["groups"])[0]["fully_interpreted"]
            is False
        )


def test_reverse_pages_keep_one_group_each_and_dated_catalog_links(
    tmp_path: Path,
) -> None:
    bundle = consumer_bundle(tmp_path, many_groups=True)
    with open_reference_bundle(bundle) as (connection, _):
        pages = [
            code_memberships(
                connection, "icd10-pl", "E11.0", "1a", date(2026, 7, 1), page
            )
            for page in (1, 2)
        ]
        assert [page["total"] for page in pages] == [102, 102]
        codes = [
            [g["code"] for g in cast(list[dict[str, object]], page["groups"])]
            for page in pages
        ]
        assert len(codes[0]) == 100 and codes[1] == ["X099", "X100"]
        assert len(set(codes[0] + codes[1])) == 102
    with TestClient(create_app(bundle)) as client:
        dated = "/slowniki/icd-10/E11.0/jgp/2026-07-01"
        first = client.get(dated)
        assert f'href="{dated}/1a/2"' in first.text
        assert recorded_path(first.text) == dated
        # Why: analytics counts a page that names another address as /404.
        for address in (f"{dated}/1a/1", f"{dated}/1a/2", f"{dated}/1ae/1"):
            assert recorded_path(client.get(address).text) == address
        second = client.get(f"{dated}/1a/2")
        assert second.status_code == 200
        assert 'href="/jgp/2026-07-01/X100"' in second.text
        assert 'href="/jgp/2026-07-01/A01"' not in second.text
        assert_designed_not_found(
            client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01/1a/3")
        )


def test_all_condition_consumers_switch_to_the_governing_release_at_date_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.ingest.jgp_conditions_manifest import ConditionsExpectation
    from minos.store.reference import read_artifact_manifest

    bundle = consumer_bundle(tmp_path)
    dataset = read_artifact_manifest(bundle).dataset
    current_catalog = dataset.catalogs[0]
    previous_catalog = stage_catalog(
        tmp_path,
        catalog_workbook(default_sheets()),
        release={
            "release_id": "catalog-previous",
            "baw_document_id": 43868,
            "document_url": "https://baw.nfz.gov.pl/NFZ/document/43868/Synthetic",
            "service_from": date(2026, 5, 1),
            "published_on": date(2026, 4, 30),
            "act_date": date(2026, 4, 29),
            "entry_into_force": date(2026, 5, 1),
        },
    )
    current_catalog = current_catalog.model_copy(
        update={"supersedes": previous_catalog.release_id}
    )

    def previous_members(sheet: Worksheet) -> None:
        if sheet.title == "Charakterystyka":
            sheet["C11"] = "G60.4 Previous-only literal diagnosis"

    content = workbook(original=True, edit=previous_members)
    previous = source_manifest(content, original=True)
    counts = previous.sheets["1a"].model_dump()
    counts["unique_members"] -= 1
    previous = previous.model_copy(
        update={
            "catalog_release_id": previous_catalog.release_id,
            "sheets": {"1a": ConditionsExpectation.model_validate(counts)},
        }
    )
    _ = (tmp_path / "blobs/sha256" / previous.workbook.sha256).write_bytes(content)
    data = dataset.model_dump(mode="json")
    data["catalogs"] = [
        previous_catalog.model_dump(mode="json"),
        current_catalog.model_dump(mode="json"),
    ]
    data["characteristics"] = [
        previous.model_dump(mode="json"),
        dataset.characteristics[0]
        .model_copy(update={"supersedes": previous.release_id})
        .model_dump(mode="json"),
    ]
    selected = DatasetManifest.model_validate_json(json.dumps(data))
    _ = build_reference_artifact(selected, tmp_path, tmp_path / "two-releases")
    asked: list[str] = []

    def under_18(_connection: object, release: str) -> frozenset[str]:
        asked.append(release)
        return frozenset()

    monkeypatch.setattr("minos.http.app.groups_under_18", under_18)
    with TestClient(create_app(tmp_path / "two-releases")) as client:
        for date_text, release_id, has_e11 in (
            ("2026-06-30", previous.release_id, False),
            ("2026-07-01", dataset.characteristics[0].release_id, True),
        ):
            group = cast(
                dict[str, object],
                client.get(f"/api/v1/jgp/{date_text}/groups/A01").json(),
            )
            conditions = cast(dict[str, object], group["conditions"])
            assert (
                cast(dict[str, object], conditions["source"])["release_id"]
                == release_id
            )
            listing = cast(
                dict[str, object],
                client.get(f"/api/v1/jgp/{date_text}/lists/1a/2/pages/1").json(),
            )
            assert (
                cast(dict[str, object], listing["source"])["release_id"] == release_id
            )
            assert (
                any(
                    m["code"] == "E11.0"
                    for m in cast(list[dict[str, object]], listing["members"])
                )
                is has_e11
            )
            reverse = client.get(f"/slowniki/icd-10/E11.0/jgp/{date_text}")
            assert reverse.status_code == 200 and release_id in reverse.text
            assert (f'href="/jgp/{date_text}/A01"' in reverse.text) is has_e11
            assert asked[-1] == release_id
            page = client.get(f"/jgp/{date_text}/listy/1a/2/1")
            assert (
                f'href="/slowniki/icd-10/E11.0/jgp/{date_text}"' in page.text
            ) is has_e11


def test_a_code_page_marks_the_children_groups_of_the_release_it_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.store.reference import read_artifact_manifest

    bundle = consumer_bundle(tmp_path)
    shown = read_artifact_manifest(bundle).dataset.characteristics[0].release_id
    asked: list[str] = []

    def under_18(_connection: object, release: str) -> frozenset[str]:
        asked.append(release)
        return frozenset({"A01"} if release == shown else ())

    monkeypatch.setattr("minos.http.app.groups_under_18", under_18)
    with TestClient(create_app(bundle)) as client:
        path = "/slowniki/icd-10/E11.0"
        source = client.get(f"{path}/jgp/2026-07-01").text

        assert "poniżej 18 r.ż.</span>" in client.get(path).text
        assert "poniżej 18 r.ż.</span>" in source
        assert asked == [shown]


def test_dated_concept_routes_keep_dates_errors_cache_and_query_privacy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        caplog.set_level(logging.INFO, logger="minos.http")
        dated = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01")
        assert dated.status_code == 200
        assert dated.headers["cache-control"].startswith("public")
        assert 'content="noindex, follow"' in dated.text
        undated = client.get("/slowniki/icd-10/E11.0")
        # "Today" changes at midnight in Poland: cacheable, but never past it.
        assert undated.status_code == 200
        cache = undated.headers["cache-control"]
        assert cache.startswith("public, max-age=")
        assert 0 < int(cache.rsplit("=", 1)[1]) <= 3600
        assert (
            '<link rel="canonical" href="https://minoshealth.pl/slowniki/icd-10/E11.0/jgp/2026-07-01">'
            in dated.text
        )
        assert 'href="/jgp/2026-07-01/A01"' in dated.text
        for day in ("2026-06-30", "20260701", "2026-02-30"):
            response = client.get(f"/slowniki/icd-10/E11.0/jgp/{day}")
            assert (
                response.status_code == 404
                and response.headers["cache-control"] == "no-store"
            )
        uncovered = client.get("/slowniki/icd-10/E11.0/jgp/2026-06-30")
        assert uncovered.headers["content-type"].startswith("text/html")
        assert "Brak zweryfikowanego katalogu JGP dla tego dnia" in uncovered.text
        refused = client.get(
            "/slowniki/icd-10/E11.0/jgp/2026-07-01?query=PRIVATE_QUERY_SENTINEL"
        )
        assert refused.status_code == 400
        assert (
            "PRIVATE_QUERY_SENTINEL" not in caplog.text and "E11.0" not in caplog.text
        )


def test_pending_modifier_candidate_never_changes_catalog_binding(
    tmp_path: Path,
) -> None:
    from minos.store.reference import read_artifact_manifest
    from tests.integration.test_jgp_modifiers_reference import stage_modifiers

    bundle = consumer_bundle(tmp_path)
    dataset = read_artifact_manifest(bundle).dataset
    data = dataset.model_dump(mode="json")
    modifier = stage_modifiers(tmp_path)
    data["modifiers"] = [modifier.model_dump(mode="json")]
    catalog_id = dataset.catalogs[0].release_id
    data["modifier_candidates"] = [
        {
            "catalog_release_id": catalog_id,
            "modifier_release_id": modifier.release_id,
            "status": "pending_legal_review",
            "evidence": "Synthetic pending review; unknown group A02 is retained",
        }
    ]
    selected = DatasetManifest.model_validate_json(json.dumps(data))
    _ = build_reference_artifact(selected, tmp_path, tmp_path / "candidate-bundle")
    with TestClient(create_app(tmp_path / "candidate-bundle")) as client:
        answer = cast(
            dict[str, object], client.get("/api/v1/jgp/2026-07-01/groups/A01").json()
        )
        ruleset = cast(dict[str, object], answer["ruleset"])
        modifiers = cast(dict[str, object], ruleset["modifiers"])
        assert modifiers["binding"] == "unbound"
        candidate = cast(dict[str, object], modifiers["review_candidate"])
        assert candidate["generation"] == 100
        assert candidate["status"] == "pending_legal_review"
        assert "final_points" not in answer
    report = (tmp_path / "candidate-bundle/review.txt").read_text()
    # Checked per catalog window of each mapping's months, never one catalog.
    assert "remain unresolved: A02 in " in report and "block binding" in report


def test_pages_for_today_link_each_other_by_their_undated_urls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Search engines may index only the undated pages (#342), so today's pages
    # must lead to them rather than to dated twins that robots.txt disallows.
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: date(2026, 7, 1))
    monkeypatch.setattr("minos.http.jgp.today_in_poland", lambda: date(2026, 7, 1))
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        concept = client.get("/slowniki/icd-10/E11.0").text
        group = client.get("/jgp/A01").text
        dated_concept = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01").text
        dated_group = client.get("/jgp/2026-07-01/A01").text
    assert 'href="/jgp/A01"' in concept and 'href="/jgp/2026-07-01/A01"' not in concept
    assert re.search(r'href="/jgp#k-1a-[0-9]+">Pokaż w katalogu', group)
    assert 'href="/jgp/2026-07-01#' not in group
    assert code_link("icd10-pl", "E11.0", "2026-07-01", True, current=True) == (
        '<a href="/slowniki/icd-10/E11.0"><span class="code-chip">E11.0</span></a>'
    )
    assert 'href="/slowniki/icd-10/E11.0/jgp/2026-07-01"' in code_link(
        "icd10-pl", "E11.0", "2026-07-01", True
    )
    assert 'href="/jgp/2026-07-01/A01"' in dated_concept
    assert 'href="/jgp/2026-07-01#' in dated_group


def test_undated_concept_page_survives_a_missing_time_zone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.domain.jgp_ruleset import TimeZoneUnavailable

    def unavailable() -> object:
        raise TimeZoneUnavailable("no tzdata")

    monkeypatch.setattr("minos.http.app.today_in_poland", unavailable)
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        page = client.get("/slowniki/icd-10/E11.0")
    assert page.status_code == 200
    assert "E11.0" in page.text and 'id="jgp-date"' not in page.text


def test_group_page_without_characteristics_shows_no_build_jargon(
    tmp_path: Path,
) -> None:
    from tests.integration.test_jgp_api import lineage_bundle

    with TestClient(create_app(lineage_bundle(tmp_path))) as client:
        page = client.get("/jgp/2026-07-10/PZD02")
        api = cast(
            dict[str, object],
            client.get("/api/v1/jgp/2026-07-10/groups/PZD02").json(),
        )
    assert page.status_code == 200
    assert "Warunki grupy" not in page.text and "pakiet" not in page.text
    assert "Charakterystyka referencyjna" not in page.text
    assert api["conditions"] == {"status": "not_in_bundle"}


def test_pages_start_with_the_answer_and_keep_the_notes_one_click_away(
    tmp_path: Path,
) -> None:
    def part(page: str, start: str, end: str) -> str:
        return page[page.index(start) : page.index(end)]

    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        group = client.get("/jgp/2026-07-01/A01").text
        code = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01").text

    lead = part(group, '"answer-lead"', '"answer-main"')
    assert "pkt</strong> bazowych" in lead
    assert "Punkty bazowe" not in lead
    rail = group[group.index('"answer-rail"') :]
    assert "Punkty bazowe wg katalogu, bez modyfikatorów" in rail
    assert "Charakterystyka referencyjna, nie wynik grupowania" in rail

    lead = part(code, '"answer-lead"', '"answer-main"')
    assert "występuje w" in lead
    assert "Punkty bazowe" not in lead and "stan na" not in lead
    rail = code[code.index('"answer-rail"') :]
    assert "Punkty bazowe z katalogu, bez modyfikatorów" in rail
    assert part(code, '"answer-meta"', '"answer-lead"').count('href="#jgp-date"') == 1
    assert code.count('id="jgp-date"') == 1
    assert "licencja CC BY-NC-SA" in part(code, '"answer-main"', '"answer-rail"')
    assert "Źródła: słownik" not in code


def test_structured_rules_read_as_a_nested_tree_in_polish(tmp_path: Path) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        group = client.get("/jgp/2026-07-01/A01").text
        listing = client.get("/jgp/2026-07-01/listy/1a/1/1").text
        diagnosis = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01").text
    rules = group[group.index('<ul class="jgp-rules">') :]
    assert rules.startswith(
        '<ul class="jgp-rules"><li><strong>Wszystkie poniższe elementy</strong>'
    )
    assert "<ul><li><strong>Wskazanie procedury</strong>" in rules
    assert " - zapisy " not in group and "Korzenie" not in group
    assert "2 pozycje źródłowe" in group and "pozycji źródłowych)" not in group
    # Inline row references never borrow the bordered block style.
    assert '<span class="detail-source">' not in group + listing
    assert '<span class="code-chip">100.01</span>' in listing
    assert "<span>100.01 " not in listing
    visible = group.split("<details><summary>Pochodzenie", 1)[0]
    assert "SHA-256 skoroszytu" not in visible
    assert "Grupy zabiegowe kierowane procedurą" in diagnosis


@pytest.mark.parametrize(
    ("count", "text"),
    [
        (1, "1 pozycja źródłowa"),
        (3, "3 pozycje źródłowe"),
        (5, "5 pozycji źródłowych"),
        (12, "12 pozycji źródłowych"),
        (22, "22 pozycje źródłowe"),
    ],
)
def test_source_position_counts_agree_in_polish(count: int, text: str) -> None:
    from minos.http.jgp_condition_pages import source_positions

    assert source_positions(count) == text


@pytest.mark.parametrize(
    "variant", [{}, {"unsupported": True}, {"many_groups": True}], ids=str
)
def test_cached_memberships_equal_the_sql_answer_for_every_listed_code(
    tmp_path: Path, variant: dict[str, bool]
) -> None:
    # The cache replaces per-request selector reachability (#225); the full
    # SQL stays the reference for every code, catalog, page and status.
    bundle = consumer_bundle(tmp_path, **variant)
    cache = BundleCache()
    with open_reference_bundle(bundle) as (connection, _):
        listed = cast(
            list[tuple[str, str]],
            connection.execute(
                "SELECT DISTINCT system,code FROM directional_member ORDER BY 1,2"
            ).fetchall(),
        )
        assert listed
        totals: list[int] = []
        for system, code in [*listed, ("icd10-pl", "Z99.9")]:
            catalogs: tuple[Catalog, ...] = ("1a", "1ae")
            for catalog in catalogs:
                for page in (1, 2):
                    arguments = (
                        connection,
                        cast(c.System, system),
                        code,
                        catalog,
                        date(2026, 7, 1),
                        page,
                    )
                    try:
                        expected = code_memberships(*arguments)
                    except (NoRulesetForDate, SearchInputError) as error:
                        with pytest.raises(type(error)):
                            _ = code_memberships(*arguments, cache)
                        continue
                    assert code_memberships(*arguments, cache) == expected
                    totals.append(cast(int, expected["total"]))
        assert any(total > 0 for total in totals)
        if variant.get("many_groups"):
            assert max(totals) > 100  # the second page holds groups


def test_a_code_page_states_shared_source_terms_once(tmp_path: Path) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        page = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01").text

    assert "<summary>Źródła: katalogi 1a i 1ae</summary>" in page
    assert page.count("SHA-256 skoroszytu") == 1
    assert "Charakterystyka 1a." in page and "Charakterystyka 1ae." in page


def test_catalogs_with_different_terms_keep_their_own() -> None:
    def answer(catalog: str, digest: str) -> dict[str, object]:
        return {
            "status": "covered",
            "groups": [],
            "total": 0,
            "page": 1,
            "source": {
                "catalog": catalog,
                "act_number": "1/2026/DSOZ",
                "worksheet": f"Charakterystyka {catalog}",
                "source_url": "https://example.test/file",
                "release_id": "release",
                "sha256": digest,
                "publisher": "NFZ",
                "license": "terms",
                "notices": [],
                "service_date_after_knowledge": False,
            },
        }

    panel = membership_panel(
        [answer("1a", "a" * 64), answer("1ae", "b" * 64)],
        slug="icd-9",
        code="00.1",
        day="2026-07-01",
        date_bar="",
        shared="",
    )

    assert "Źródła: katalog 1a<" in panel.sources
    assert "Źródła: katalog 1ae<" in panel.sources
    assert "a" * 64 in panel.sources and "b" * 64 in panel.sources


def test_a_code_description_names_the_groups_of_that_code(tmp_path: Path) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path))) as client:
        page = client.get("/slowniki/icd-10/E11.0/jgp/2026-07-01").text

    found = re.search(r'<meta name="description" content="([^"]*)">', page)
    assert found is not None
    assert found[1].startswith("Kod ICD-10 E11.0: Wariant zerowy. 1 grupa JGP (A01)")
    assert "Uwagi źródła, kody podrzędne" not in found[1]
