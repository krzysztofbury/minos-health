import json
import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import pytest

from minos.domain.normalization import normalize_description
from minos.domain.reference import (
    ConceptDescription,
    QueryLimitError,
    ReferenceNode,
    ReferenceRelation,
    SourceHeader,
)
from minos.domain.search import SearchHit, SearchRequest, prepare_query
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.reference_build import (
    finalize_reference,
    initialize_reference,
)
from minos.store.search import search_reference
from minos.store.search_hydration import load_hits
from tests.fixtures.records import Release, freeze_views, import_lines

ROOT = Path(__file__).parents[2]
MANIFEST = DatasetManifest.model_validate_json(
    (ROOT / "manifests/sources/icd10-synthetic.json").read_bytes()
)
RELEASE = MANIFEST.sources[0].release_id

type Edges = Sequence[tuple[int, int]]


def _concept(
    ordinal: int,
    text: str,
    attributes: tuple[tuple[str, str], ...] = (),
    code: str | None = None,
) -> ReferenceNode:
    code = code or f"C{ordinal}"
    description = ConceptDescription(
        "pl", "preferred", text, normalize_description(text)
    )
    return ReferenceNode(
        ordinal, code, text, attributes, "classification", code, (description,)
    )


@contextmanager
def _database(
    releases: dict[str, tuple[Sequence[ReferenceNode], Edges]],
) -> Generator[sqlite3.Connection]:
    """The first release is searched; the others support it."""
    connection = sqlite3.connect(":memory:", autocommit=True)
    try:
        _ = connection.execute("PRAGMA foreign_keys=ON")
        _ = connection.execute("BEGIN")
        initialize_reference(connection, MANIFEST)
        lines: list[list[Release]] = []
        for release, (nodes, edges) in releases.items():
            source = MANIFEST.sources[0]
            expected = source.expected.model_copy(
                update={
                    "nodes": len(nodes),
                    "relations": len(edges),
                    "concepts": sum(node.lookup_code is not None for node in nodes),
                    "descriptions": sum(len(node.descriptions) for node in nodes),
                }
            )
            changes = {"release_id": release, "expected": expected}
            events: list[SourceHeader | ReferenceNode | ReferenceRelation] = [
                SourceHeader((), ()),
                *nodes,
                *(ReferenceRelation(*edge, "contains") for edge in edges),
            ]
            lines.append([(source.model_copy(update=changes), events)])
        import_lines(connection, *lines)
        supporting = dict.fromkeys(list(releases)[1:], RELEASE)
        _ = connection.execute(
            "INSERT INTO build_metadata VALUES ('supporting_sources', ?)",
            (json.dumps(supporting),),
        )
        _ = finalize_reference(connection)
        _ = connection.execute("COMMIT")
        yield connection
    finally:
        connection.close()


def _search(connection: sqlite3.Connection, limit: int = 10) -> tuple[SearchHit, ...]:
    return search_reference(
        connection,
        SearchRequest("icd10-pl", prepare_query("badanie"), RELEASE, limit=limit),
    ).hits


def test_statements_do_not_grow_with_the_number_of_hits() -> None:
    nodes = [_concept(1, "Rozdział")]
    edges: list[tuple[int, int]] = []
    for ordinal in range(2, 82, 2):
        nodes += [
            _concept(ordinal, f"Grupa {ordinal}"),
            _concept(ordinal + 1, f"Badanie {ordinal}", (("opis", f"o{ordinal}"),)),
        ]
        edges += [(1, ordinal), (ordinal, ordinal + 1)]
    counts: dict[int, int] = {}
    with _database({RELEASE: (nodes, edges), "support": (nodes, edges)}) as connection:
        for limit in (2, 30):
            statements: list[str] = []
            connection.set_trace_callback(statements.append)
            hits = _search(connection, limit)
            connection.set_trace_callback(None)
            assert len(hits) == limit
            assert all(hit.supporting_contexts for hit in hits)
            assert all(hit.source_attributes for hit in hits)
            counts[limit] = len(statements)
    assert counts[30] == counts[2]


def test_each_hit_keeps_its_own_evidence_when_hits_share_ancestors() -> None:
    note = ReferenceNode(6, "", "Badanie w uwadze", (("typ", "uwaga"),), "text", None)
    nodes = [
        _concept(1, "Rozdział"),
        _concept(2, "Grupa"),
        _concept(3, "Badanie pierwsze", (("z", "1"), ("a", "2"))),
        _concept(4, "Badanie drugie"),
        _concept(5, "Zabieg", (("status", "A"),)),
        note,
    ]
    edges = [(1, 2), (1, 4), (2, 3), (2, 4), (3, 4), (2, 5), (5, 6)]
    support = [
        _concept(1, "Tom", code="T"),
        _concept(2, "Badanie", code="C4"),
        _concept(3, "Badanie", code="C3"),
    ]
    with _database(
        {
            RELEASE: (nodes, edges),
            "support-b": (support, [(1, 2), (1, 3)]),
            "support-a": (support[:2], [(1, 2)]),
        }
    ) as connection:
        hits = {hit.code: hit for hit in _search(connection)}

    def evidence(code: str) -> tuple[object, ...]:
        hit = hits[code]
        return (
            [node.ordinal for node in hit.context_nodes],
            hit.context_edges,
            hit.source_attributes,
            hit.matched_source_attributes,
            [
                (item.release_id, item.node_ordinal, item.edges)
                for item in hit.supporting_contexts
            ],
        )

    assert set(hits) == {"C3", "C4", "C5"}
    first = (("z", "1"), ("a", "2"))
    assert evidence("C3") == (
        [1, 2, 3],
        ((1, 2), (2, 3)),
        first,
        first,
        [("support-b", 3, ((1, 3),))],
    )
    assert evidence("C4") == (
        [1, 2, 3, 4],
        ((1, 2), (1, 4), (2, 3), (2, 4), (3, 4)),
        (),
        (),
        [("support-a", 2, ((1, 2),)), ("support-b", 2, ((1, 2),))],
    )
    assert evidence("C5") == (
        [1, 2, 5, 6],
        ((1, 2), (2, 5), (5, 6)),
        (("status", "A"),),
        (("typ", "uwaga"),),
        [],
    )
    assert hits["C5"].matched_text == "Badanie w uwadze"


def _graph(
    ancestors: int, edges: Edges, others: int = 4
) -> tuple[list[ReferenceNode], Edges]:
    """One hit under this many ancestors, then other hits under one other node."""
    hit, other = ancestors + 1, ancestors + 2
    last = other + others if others else hit
    texts = {ordinal: "Węzeł" for ordinal in (*range(1, hit), other)}
    nodes = [
        _concept(ordinal, f"{texts.get(ordinal, 'Badanie')} {ordinal}")
        for ordinal in range(1, last + 1)
    ]
    return nodes, [*edges, *((other, other + step) for step in range(1, others + 1))]


def _dense(count: int) -> Edges:
    """Edges to the hit come first, so that every node stays its ancestor."""
    every = [(low, high) for high in range(2, 48) for low in range(1, high)]
    return sorted(every, key=lambda edge: edge[1] != 47)[:count]


def _chain(ancestors: int) -> Edges:
    return [(node, node + 1) for node in range(1, ancestors + 1)]


@pytest.mark.parametrize(
    "allowed,refused,results,edges,message",
    [
        pytest.param(
            _graph(64, _chain(64)),
            _graph(65, _chain(65)),
            5,
            64,
            "graph limits",
            id="depth",
        ),
        pytest.param(
            _graph(64, [*_chain(64), (30, 66)]),
            _graph(65, [*_chain(65), (30, 67)]),
            5,
            64,
            "graph limits",
            id="depth with other hits halfway up",
        ),
        pytest.param(
            _graph(256, [(node, 257) for node in range(1, 257)]),
            _graph(257, [(node, 258) for node in range(1, 258)]),
            5,
            256,
            "graph limits",
            id="ancestors",
        ),
        pytest.param(
            _graph(46, _dense(1024)),
            _graph(46, _dense(1025)),
            5,
            1024,
            "edge limit",
            id="edges",
        ),
        pytest.param(
            _graph(46, _dense(1024), others=0),
            _graph(46, _dense(1025), others=0),
            1,
            1024,
            "edge limit",
            id="edges of a hit alone",
        ),
    ],
)
def test_one_oversized_context_is_refused(
    allowed: tuple[list[ReferenceNode], Edges],
    refused: tuple[list[ReferenceNode], Edges],
    results: int,
    edges: int,
    message: str,
) -> None:
    with _database({RELEASE: allowed}) as connection:
        hits = _search(connection)
        assert len(hits) == results
        assert max(len(hit.context_edges) for hit in hits) == edges
    with _database({RELEASE: refused}) as connection:
        with pytest.raises(QueryLimitError, match=message):
            _ = _search(connection)


@pytest.mark.parametrize("results", [1, 5])
def test_one_hit_past_the_attribute_limit_is_refused(results: int) -> None:
    full = tuple((f"n{order}", "x") for order in range(16))
    nodes = [_concept(1, "Badanie 1", full)]
    nodes += [_concept(n, f"Badanie {n}") for n in range(2, results + 1)]
    with _database({RELEASE: (nodes, [])}) as connection:
        assert max(len(hit.source_attributes) for hit in _search(connection)) == 16
        freeze_views(connection)
        _ = connection.execute(
            "INSERT INTO reference_node_attribute VALUES (?, 1, 17, 'n16', 'x')",
            (RELEASE,),
        )
        with pytest.raises(QueryLimitError, match="attributes exceed limit"):
            _ = _search(connection)


@pytest.mark.parametrize("results", [1, 5])
@pytest.mark.parametrize("sources", [16, 17])
def test_one_hit_past_the_supporting_limit_is_refused(
    sources: int, results: int
) -> None:
    nodes = [_concept(n, f"Badanie {n}") for n in range(1, results + 1)]
    support: dict[str, tuple[Sequence[ReferenceNode], Edges]] = {
        f"support-{number:02}": (nodes[:1], []) for number in range(sources)
    }
    with _database({RELEASE: (nodes, []), **support}) as connection:
        if sources == 16:
            hits = _search(connection)
            counts = sorted(len(hit.supporting_contexts) for hit in hits)
            assert counts == [0] * (results - 1) + [16]
        else:
            with pytest.raises(QueryLimitError, match="source limit"):
                _ = _search(connection)


def test_loading_refuses_texts_past_the_output_limit_by_itself() -> None:
    text = "x" * 60_000
    nodes = [_concept(n, f"Badanie {n}", (("opis", text),)) for n in range(1, 41)]
    with _database({RELEASE: (nodes, [])}) as connection:
        documents = cast(
            list[tuple[int, int]],
            connection.execute(
                "SELECT node_ordinal, id FROM search_document"
            ).fetchall(),
        )
        with pytest.raises(QueryLimitError, match="output exceeds"):
            _ = load_hits(
                connection, RELEASE, [(*row, "prefix_tokens") for row in documents]
            )
