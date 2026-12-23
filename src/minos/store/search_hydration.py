"""Load the evidence and context of every search hit together (#471).

One hit at a time cost about 12 statements each. Here a search reads documents,
supporting nodes, one hierarchy level, context nodes and attributes for all its
hits at once, so the statement count follows the depth of the hierarchy and not
the number of hits.

A row limit over a batch is the per-hit limit times the hits, plus one: reading
that many rows proves that some hit is past its own limit. Below it every row
was read, and each hit is then held to its own limit.
"""

import json
import sqlite3
from collections.abc import Iterable, Sequence
from typing import cast, final

from minos.domain.reference import ArtifactError, NodeKind, QueryLimitError
from minos.domain.search import ContextNode, MatchType, SearchHit, SupportingContext
from minos.store.reference_build import reference_sql, release_sql

MAX_OUTPUT_CHARACTERS = 512 * 1024
_MAX_DEPTH = 64
_MAX_ANCESTORS = 256
_MAX_EDGES = 1024
_MAX_ATTRIBUTES = 16
_MAX_SUPPORTING = 16

type _Node = tuple[str, int]
type _Parents = dict[_Node, list[int]]
type _Attributes = tuple[tuple[str, str], ...]
type _Context = tuple[tuple[ContextNode, ...], tuple[tuple[int, int], ...]]


@final
class _LoadedText:
    """Refuse a batch once its distinct texts alone pass the output limit.

    Every loaded text is part of at least one hit, so the search would be
    refused anyway; stopping here keeps the rest of the batch out of memory.
    """

    def __init__(self) -> None:
        self._characters = 0

    def add(self, *texts: str) -> None:
        self._characters += sum(len(text) for text in texts)
        if self._characters > MAX_OUTPUT_CHARACTERS:
            raise QueryLimitError("search output exceeds character limit")


def load_hits(
    connection: sqlite3.Connection,
    release: str,
    selected: Sequence[tuple[int, int, MatchType]],
) -> list[SearchHit]:
    if not selected:
        return []
    loaded = _LoadedText()
    documents = _documents(
        connection,
        release,
        [document for _ordinal, document, _kind in selected],
        loaded,
    )
    ordinals = sorted({ordinal for ordinal, _document, _kind in selected})
    supporting = _supporting_nodes(connection, release, ordinals)
    matched = {row[0] for row in documents.values()}
    contexts = _contexts(
        connection,
        {(release, ordinal) for ordinal in matched}
        | {node for nodes in supporting.values() for node in nodes},
        loaded,
    )
    attributes = _source_attributes(
        connection, release, sorted(matched.union(ordinals)), loaded
    )
    hits: list[SearchHit] = []
    for ordinal, document, match_type in selected:
        source, language, description_type, text = documents[document]
        nodes, edges = contexts[release, source]
        target = next((node for node in nodes if node.ordinal == ordinal), None)
        if target is None:
            raise ArtifactError("search attribution is outside source context")
        hits.append(
            SearchHit(
                ordinal,
                target.code,
                target.source_code,
                target.label,
                target.kind,
                match_type,
                source,
                text,
                description_type,
                language,
                nodes,
                edges,
                attributes.get(ordinal, ()),
                attributes.get(source, ()),
                tuple(
                    SupportingContext(*node, *contexts[node])
                    for node in supporting.get(ordinal, ())
                ),
            )
        )
    return hits


def _documents(
    connection: sqlite3.Connection,
    release: str,
    documents: list[int],
    loaded: _LoadedText,
) -> dict[int, tuple[int, str, str, str]]:
    found: dict[int, tuple[int, str, str, str]] = {}
    for document, ordinal, language, description_type, text in cast(
        Iterable[tuple[int, int, str, str, str]],
        connection.execute(
            release_sql(connection, "search_documents.sql"),
            {"release_id": release, "documents": json.dumps(documents)},
        ),
    ):
        loaded.add(text)
        found[document] = (ordinal, language, description_type, text)
    if not found.keys() >= set(documents):
        raise ArtifactError("search evidence is unresolved")
    return found


def _supporting_nodes(
    connection: sqlite3.Connection, release: str, ordinals: list[int]
) -> dict[int, list[_Node]]:
    """The same codes in the releases that support this one, by release."""
    found: dict[int, list[_Node]] = {}
    for ordinal, source, node in cast(
        list[tuple[int, str, int]],
        connection.execute(
            reference_sql("queries/search_supporting_nodes.sql"),
            {
                "release_id": release,
                "ordinals": json.dumps(ordinals),
                "row_limit": _MAX_SUPPORTING * len(ordinals) + 1,
            },
        ).fetchall(),
    ):
        found.setdefault(ordinal, []).append((source, node))
    if any(len(nodes) > _MAX_SUPPORTING for nodes in found.values()):
        raise QueryLimitError("supporting context exceeds source limit")
    return found


def _source_attributes(
    connection: sqlite3.Connection,
    release: str,
    ordinals: list[int],
    loaded: _LoadedText,
) -> dict[int, _Attributes]:
    found: dict[int, list[tuple[int, str, str]]] = {}
    for ordinal, order, name, text in cast(
        Iterable[tuple[int, int, str, str]],
        connection.execute(
            reference_sql("queries/search_source_attributes.sql"),
            {
                "release_id": release,
                "ordinals": json.dumps(ordinals),
                "row_limit": _MAX_ATTRIBUTES * len(ordinals) + 1,
            },
        ),
    ):
        loaded.add(name, text)
        found.setdefault(ordinal, []).append((order, name, text))
    if any(len(rows) > _MAX_ATTRIBUTES for rows in found.values()):
        raise QueryLimitError("search source attributes exceed limit")
    return {
        ordinal: tuple((name, text) for _order, name, text in sorted(rows))
        for ordinal, rows in found.items()
    }


def _contexts(
    connection: sqlite3.Connection, starts: set[_Node], loaded: _LoadedText
) -> dict[_Node, _Context]:
    parents = _parents(connection, starts)
    closures = {start: _closure(parents, start) for start in starts}
    wanted = {
        (release, ordinal)
        for (release, _start), closure in closures.items()
        for ordinal in closure
    }
    nodes: dict[_Node, ContextNode] = {}
    for release, ordinal, code, source_code, label, kind in cast(
        Iterable[tuple[str, int, str | None, str, str, str]],
        connection.execute(
            release_sql(connection, "search_context_nodes.sql"),
            {"nodes": json.dumps(sorted(wanted))},
        ),
    ):
        loaded.add(label)
        nodes[release, ordinal] = ContextNode(
            ordinal, code, source_code, label, cast(NodeKind, kind)
        )
    contexts: dict[_Node, _Context] = {}
    for start, closure in closures.items():
        release = start[0]
        edges = sorted(
            (parent, child)
            for child in closure
            for parent in parents.get((release, child), ())
        )
        if len(edges) > _MAX_EDGES:
            raise QueryLimitError("search context exceeds edge limit")
        contexts[start] = (
            tuple(nodes[release, ordinal] for ordinal in closure),
            tuple(edges),
        )
    return contexts


def _parents(connection: sqlite3.Connection, starts: set[_Node]) -> _Parents:
    """Every node above the starts, one level of all of them per statement.

    Not a recursive query: see store/hierarchy_walk.py (#294).
    """
    sql = reference_sql("queries/search_context_parents.sql")
    parents: _Parents = {}
    remaining = _MAX_EDGES * len(starts)
    seen = set(starts)
    frontier = starts
    for _depth in range(_MAX_DEPTH + 1):
        rows = cast(
            list[tuple[str, int, int]],
            connection.execute(
                sql,
                {"nodes": json.dumps(sorted(frontier)), "row_limit": remaining + 1},
            ).fetchall(),
        )
        remaining -= len(rows)
        if remaining < 0:
            raise QueryLimitError("search context exceeds edge limit")
        for release, parent, child in rows:
            parents.setdefault((release, child), []).append(parent)
        frontier = {(release, parent) for release, parent, _child in rows} - seen
        if not frontier:
            return parents
        seen |= frontier
    raise QueryLimitError("search context exceeds graph limits")


def _closure(parents: _Parents, start: _Node) -> list[int]:
    """A node and everything above it, in ordinal order."""
    release, ordinal = start
    seen = {ordinal}
    frontier = seen
    depth = 0
    while (
        frontier := {
            parent for child in frontier for parent in parents.get((release, child), ())
        }
        - seen
    ):
        depth += 1
        seen |= frontier
        if depth > _MAX_DEPTH or len(seen) > _MAX_ANCESTORS + 1:
            raise QueryLimitError("search context exceeds graph limits")
    return sorted(seen)
