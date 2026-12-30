"""One missing list of a group, proven by reevaluation; never a coding suggestion."""

from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import replace
from datetime import date

from minos.domain import jgp_conditions as c
from minos.domain.grouper_candidates import Candidate
from minos.domain.grouper_rules import (
    CodeKind,
    GroupEvaluation,
    GroupRules,
    MissingCodes,
    ProcedurePlace,
)
from minos.grouper.conditions import Facts, evaluate_group

MAX_MISSING_GROUPS = 3
# Why: each trial walks every reported procedure, and a hint must not use up the evaluation limit of a stay that is answered without one.
MAX_HINTED_PROCEDURES = 50
UNNAMED_LIST = "poniższa lista"


def stay_missing_codes(
    candidates: Sequence[Candidate],
    rules: Sequence[GroupRules],
    evaluations: Sequence[GroupEvaluation],
    facts: Facts,
    ranks: Mapping[str, int],
    place: ProcedurePlace | None,
) -> tuple[tuple[MissingCodes, ...], int]:
    """The hints of the first groups in catalog order, and how many groups have one.

    Only groups that list a reported procedure count. Without one, the groups of
    the reported diagnosis do, unless they are too many to mean anything.
    """
    if len(facts.procedures) > MAX_HINTED_PROCEDURES:
        return (), 0
    rows = list(zip(candidates, rules, evaluations, strict=True))
    operated = [row for row in rows if _lists_a_procedure(row[0], row[1])]
    found: list[tuple[MissingCodes, ...]] = []
    for candidate, item, evaluation in operated or rows:
        if candidate.basis == "retained_fact" and (
            ways := missing_codes(item, facts, evaluation, ranks, place)
        ):
            found.append(ways)
        # Why: a common diagnosis is on generic lists of dozens of unrelated groups, and any three of them would be arbitrary.
        if not operated and len(found) > MAX_MISSING_GROUPS:
            return (), 0
    shown = found[:MAX_MISSING_GROUPS]
    return tuple(hint for ways in shown for hint in ways), len(found)


def _lists_a_procedure(candidate: Candidate, rules: GroupRules) -> bool:
    return candidate.basis == "retained_fact" and any(
        node.identity in candidate.matched_nodes
        and node.kind is not None
        and not node.kind.startswith("diagnosis")
        for node in rules.nodes
    )


def missing_codes(
    rules: GroupRules,
    facts: Facts,
    result: GroupEvaluation,
    ranks: Mapping[str, int],
    place: ProcedurePlace | None,
) -> tuple[MissingCodes, ...]:
    """The lists of an invalid group from which one more code makes it valid.

    Without a `place` no added procedure can count, so none is offered.
    """
    if result.status != "invalid":
        return ()
    selectors = {item.identity: item for item in rules.selectors}
    procedures = {code for code, _, _ in facts.procedures}
    diagnoses = {facts.principal[0], *(code for code, _ in facts.secondary)}
    day = place.performed_on if place is not None else None
    found: dict[CodeKind, dict[int, frozenset[str]]] = {}
    for node, payload in _unmet(result):
        listed = selectors[payload.selector_id].codes
        if node.kind in ("procedure_presence", "procedure_count"):
            if place is None:
                continue
            found.setdefault("procedure", {})[node.identity] = _completing(
                rules,
                listed - procedures,
                ranks.get,
                lambda code: _with_procedure(facts, code, ranks.get(code), day),
            )
        # Why: a stay has exactly one principal diagnosis, so a list for it asks to replace a code, not to add one.
        elif node.kind == "diagnosis_presence" and payload.role != "principal":
            found.setdefault("diagnosis", {})[node.identity] = _completing(
                rules,
                listed - diagnoses,
                lambda _: None,
                lambda code: _with_secondary(facts, code),
            )
    return tuple(
        MissingCodes(
            rules.catalog,
            rules.code,
            kind,
            nodes := _widest(by_node),
            _labels(result, nodes),
            tuple(sorted(frozenset[str]().union(*by_node.values()))),
            place.needs if place is not None and kind == "procedure" else (),
        )
        for kind, by_node in sorted(found.items(), reverse=True)
        if any(by_node.values())
    )


def _unmet(
    result: GroupEvaluation,
) -> Generator[tuple[c.Condition, c.Presence | c.Count]]:
    """Unmet list requirements, and met ones that share their only code."""
    shared = {
        child
        for event in result.nodes
        if event.reason == "same_fact_counted_twice"
        and event.rule is not None
        and isinstance(event.rule.payload, c.Expression)
        for child in event.rule.payload.children
    }
    for event in result.nodes:
        node = event.rule
        if (
            node is not None
            and (event.verdict == "not_met" or event.node in shared)
            and isinstance(node.payload, (c.Presence, c.Count))
        ):
            yield node, node.payload


def _widest(by_node: Mapping[int, frozenset[str]]) -> tuple[int, ...]:
    """Requirements without those that another one repeats in a group's variants."""
    kept: list[int] = []
    for node in sorted(by_node, key=lambda node: (-len(by_node[node]), node)):
        if not any(by_node[node] <= by_node[k] for k in kept):
            kept.append(node)
    return tuple(sorted(kept))


def _labels(result: GroupEvaluation, nodes: tuple[int, ...]) -> tuple[str, ...]:
    labels = dict.fromkeys(
        label
        for event in result.nodes
        if event.node in nodes and event.selector is not None
        # Why: a code the source writes out is on no list, and naming the other lists would claim it.
        for label in event.selector.list_labels or ("",)
    )
    return () if labels.keys() & {"", UNNAMED_LIST} else tuple(labels)


def _with_procedure(
    facts: Facts, code: str, rank: int | None, day: date | None
) -> Facts:
    # Why: a code added without a date shares one day with every other undated one (paragraph 136).
    dates = facts.procedure_dates or (None,) * len(facts.procedures)
    return replace(
        facts,
        procedures=(*facts.procedures, (code, "retained", rank)),
        procedure_dates=(*dates, day),
    )


def _with_secondary(facts: Facts, code: str) -> Facts:
    return replace(facts, secondary=(*facts.secondary, (code, "retained")))


def _completing(
    rules: GroupRules,
    codes: frozenset[str],
    rank_of: Callable[[str], int | None],
    added: Callable[[str], Facts],
) -> frozenset[str]:
    # Why: codes of one rank on the same lists always get the same verdict, so a list of hundreds needs only a few evaluations.
    verdicts: dict[tuple[int | None, frozenset[int]], bool] = {}
    completing: set[str] = set()
    for code in codes:
        alike = (
            rank_of(code),
            frozenset(item.identity for item in rules.selectors if code in item.codes),
        )
        if alike not in verdicts:
            verdicts[alike] = evaluate_group(rules, added(code)).status == "valid"
        if verdicts[alike]:
            completing.add(code)
    return frozenset(completing)
