"""The site's dictionary and JGP pages as data, for the mobile parity bundle."""

import json
import sqlite3
from datetime import date
from typing import cast

from minos.domain.jgp_ruleset import GroupNotOnDate, NoRulesetForDate
from minos.http.app import Tree, load_trees
from minos.http.reference import ReferencePool
from minos.store.icd11_maps import map_rows
from minos.store.jgp_condition_reference import (
    code_memberships,
    list_members,
    reference_group,
)
from minos.store.jgp_ruleset import (
    catalog_calendar,
    catalog_index,
    catalog_scope_labels,
    resolve_ruleset,
)
from minos.store.jgp_statistics import group_statistics
from minos.store.komunikat import procedure_rank_evidence
from minos.store.shared_procedures import shared_procedures
from minos.store.tree import block_members, find_code, neighbours, tree_node

type Json = dict[str, object]
SAMPLED = {"icd10-pl": 40, "icd9-pl": 30, "icd11-pl": 1}


def _all(value: object) -> list[Json]:
    return cast(list[Json], value)


def _entries(items: object) -> list[object]:
    return [
        [item.get("ordinal"), item["code"], item["label"], item["has_children"],
         item["canonical"]]
        for item in _all(items)
    ]  # fmt: skip


def _values(items: object) -> list[object]:
    return [[item["measure"], item["unit"], item["amount"]] for item in _all(items)]


def _branches(children: list[Json], blocks: dict[int, list[Json]]) -> list[object]:
    return [
        [child["code"], child["label"],
         [] if child["code"] else _branches(blocks.get(cast(int, child["ordinal"]), []), blocks)]
        for child in children
    ]  # fmt: skip


def _code(
    pool: ReferencePool,
    connection: sqlite3.Connection,
    tree: Tree,
    code: str,
    day: date,
) -> Json:
    page: Json = {"system": tree.system, "code": code}
    ordinal = find_code(connection, tree.hierarchy, code)
    if ordinal is not None:
        answer = tree_node(connection, tree.hierarchy, ordinal)
        node = cast(Json, answer["node"])
        children = _all(answer["children"])
        blocks, _ = block_members(
            connection,
            tree.hierarchy,
            [cast(int, item["ordinal"]) for item in children if item["code"] is None],
        )
        path = _all(node["path"])
        above = cast(int, path[-1]["ordinal"]) if path else None
        near = (
            neighbours(connection, tree.hierarchy, above, ordinal)
            if above is not None
            else []
        )
        page |= {
            "label": node["label"],
            "canonical": node["canonical"],
            "attributes": [
                [item["key"], item["name"], item["value"]]
                for item in _all(node["attributes"])
            ],
            "notes": [
                [item["kind"], item["code"] or None, item["text"]]
                for item in _all(node["notes"])
            ],
            "path": [[item["ordinal"], item["code"]] for item in path],
            "children": _branches(children, blocks),
            "siblings": [[item["code"], item["label"]] for item in near],
        }
    maps = pool.manifest.dataset.icd11_maps
    side = "icd11" if tree.system == "icd10-pl" else "icd10"
    if maps is not None:
        page["maps"] = [
            [row["table"], row[f"{side}_code"], row[f"{side}_title"]]
            for row in map_rows(connection, maps, tree.system, code)
        ]
    release = tree.hierarchy.release_id
    if tree.system == "icd9-pl" and page.get("canonical", True):
        rank = procedure_rank_evidence(connection, pool.manifest.dataset, release, code)
        page["rank"] = [rank["rank"], rank.get("source_title", "")]
    if tree.system == "icd10-pl":
        page["shared"] = [
            [answer["catalog"], item["code"], item["label"], item["shared_groups"]]
            for answer in shared_procedures(connection, code, day, release)
            for item in _all(answer["procedures"])
        ]
    if tree.system != "icd11-pl":
        page["groups"] = _memberships(connection, tree.system, code, day)
    return page


def _memberships(
    connection: sqlite3.Connection, system: str, code: str, day: date
) -> list[object]:
    found: list[object] = []
    for catalog in ("1a", "1ae"):
        try:
            answer = code_memberships(
                connection, "icd9-pl" if system == "icd9-pl" else "icd10-pl", code, catalog, day
            )  # fmt: skip
        except NoRulesetForDate:
            continue
        found += [
            [catalog, item["code"], item["name"], item["source_title"],
             item["procedural"], _values(item["base_values"]), item["catalog_notes"],
             [[clause["text"], clause["connector"] is not None] for clause in _all(item["conditions"])],
             item["fully_interpreted"]]
            for item in _all(answer["groups"])
        ]  # fmt: skip
    return found


def _group(connection: sqlite3.Connection, ruleset: Json, code: str) -> Json:
    answer = reference_group(connection, ruleset, code, available=True)
    group = cast(Json, answer["group"])
    terms = cast(Json, answer["conditions"])
    clauses: list[object] = []
    alternative = False
    for line in _all(terms.get("source_text", [])):
        if line["own"] and line["category"] == "connector":
            alternative = True
        elif line["own"] and line["category"] == "label":
            clauses.append([" ".join(cast(str, line["text"]).split()), alternative])
            alternative = False
    return {
        "code": code,
        "group": [group[name] for name in ("catalog", "name", "product_code", "procedural", "notes")],
        "values": _values(answer["base_values"]),
        "scopes": [[item["label"], item["marker"]] for item in _all(answer["scopes"])],
        "interpreted": terms["status"] == "fully_interpreted",
        "clauses": clauses,
        "lists": [
            [item["id"], item["label"], item["system"], item["occurrences"]]
            for item in _all(terms.get("lists", []))
        ],
        "lines": [[item["row"], item["text"]] for item in _all(terms.get("source_text", []))],
        "settled": _settled(connection, code),
    }  # fmt: skip


def _settled(connection: sqlite3.Connection, code: str) -> list[object] | None:
    statistics = group_statistics(connection, code)
    if statistics is None:
        return None
    mature = cast(Json, statistics["mature"])
    return [
        [
            [item["month"], item["report_month"], item["provisional"],
             _tally(item["hospitalizations"]), item["points_ten_thousandths"]]
            for item in _all(statistics["months"])
        ],
        _tally(mature["hospitalizations"]),
        mature["points_ten_thousandths"],
        [
            [item["hospital_level"], _tally(item["hospitalizations"]),
             item["points_ten_thousandths"]]
            for item in _all(mature["levels"])
        ],
    ]  # fmt: skip


def _tally(value: object) -> list[int] | None:
    bounds = cast(dict[str, int] | None, value)
    return None if bounds is None else [bounds["min"], bounds["max"]]


def _catalog(connection: sqlite3.Connection, ruleset: Json, scope: int | None) -> Json:
    return {
        "scope": scope,
        "groups": [
            [item["catalog"], item["chapter_position"], item["chapter"], item["code"],
             item["name"], item["procedural"], item["hospitalization_hundredths"],
             item["scope_marker"]]
            for item in catalog_index(connection, ruleset, scope)
        ],
    }  # fmt: skip


def pages(pool: ReferencePool, day: date) -> Json:
    """Every kind of page the app shows, for a sample of codes and every group."""
    trees = load_trees(pool)
    with pool.borrow(seconds=None) as lease:
        connection = lease.connection
        ruleset = resolve_ruleset(connection, day, None)
        scopes = catalog_scope_labels(connection, ruleset)
        listed = cast(
            list[tuple[str, int]],
            connection.execute(
                "SELECT catalog, id FROM directional_list ORDER BY catalog, id"
            ).fetchall(),
        )
        codes: list[object] = []
        levels: list[object] = []
        for tree in trees.values():
            named = cast(
                list[tuple[str]],
                connection.execute(
                    """SELECT lookup_code FROM concept WHERE source_release_id IN (?, ?)
                    UNION SELECT code FROM characteristics_code WHERE system = ?
                    ORDER BY 1""",
                    (tree.hierarchy.release_id, tree.hierarchy.hierarchy_release_id,
                     tree.system),
                ).fetchall(),
            )  # fmt: skip
            chosen = {code for (code,) in named[:: SAMPLED[tree.system]]}
            chosen |= {
                code
                for (code,) in named
                if tree.hierarchy.supporting
                and find_code(connection, tree.hierarchy, code)
            }
            codes += [
                _code(pool, connection, tree, code, day) for code in sorted(chosen)
            ]
            levels.append({
                "system": tree.system,
                "entries": _entries(tree.roots["children"]),
                "unplaced": [
                    [item["code"], item["label"]]
                    for item in _all(tree.roots.get("unplaced", []))
                ],
            })  # fmt: skip
        groups: list[object] = []
        for (code,) in cast(
            list[tuple[str]],
            connection.execute(
                """SELECT code FROM group_definition UNION SELECT code
                FROM characteristics_group ORDER BY 1"""
            ).fetchall(),
        ):
            try:
                groups.append(_group(connection, ruleset, code))
            except GroupNotOnDate:
                groups.append({"code": code, "absent": True})
        lists: list[object] = []
        for catalog, identity in listed:
            answer = list_members(
                connection, "1a" if catalog == "1a" else "1ae", identity, day
            )
            lists.append([catalog, identity, answer["label"], answer["total_occurrences"], [
                [item["row"], item["code"], item["correspondence"] == "matched"]
                for item in _all(answer["members"])
            ]])  # fmt: skip
        return {
            "day": day.isoformat(),
            "calendar": catalog_calendar(connection),
            "scopes": [[item["position"], item["label"]] for item in scopes],
            "levels": levels,
            "codes": codes,
            "catalogs": [
                _catalog(connection, ruleset, scope)
                for scope in (
                    None,
                    *(cast(int, item["position"]) for item in scopes[:12]),
                )
            ],
            "groups": groups,
            "lists": lists,
            "settled": [
                [code, _settled(connection, code)]
                for (code,) in cast(
                    list[tuple[str]],
                    connection.execute(
                        "SELECT DISTINCT code FROM jgp_group_statistic ORDER BY code"
                    ).fetchall(),
                )
            ],
            "wards": json.loads(json.dumps(_wards(connection))),
        }


def _wards(connection: sqlite3.Connection) -> list[list[str]]:
    from minos.domain.wards import WARDS

    codes = {
        code
        for (code,) in cast(
            list[tuple[str]],
            connection.execute("SELECT code FROM specialty_code").fetchall(),
        )
    }
    return [[ward.specialty, ward.name] for ward in WARDS if ward.specialty in codes]
