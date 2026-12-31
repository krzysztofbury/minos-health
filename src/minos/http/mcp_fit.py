"""A grouping answer under the MCP result bound: parts left out, each with its count (#573).

What is left out is chosen in stages, and only as many parts as the bound needs.
Groups that did not qualify give up their detail before the groups that qualify, have
a hint or are a near miss, the largest part of a stage first. Qualifying groups follow
the ranking from its end, and its first ten are never left out.
"""

import json
from collections.abc import Callable, Iterable
from typing import Final, NamedTuple, cast

from minos.cli.grouping_output import MISSING_CODES_SHOWN

type _Json = dict[str, object]

OMITTED_NOTE: Final = (
    "Parts were left out to keep this result under 256 KiB: <name>_omitted counts"
    " what <name> lost, and groups_omitted_codes names whole groups left out."
    " get_jgp_group has a group's conditions and points, get_jgp_list the codes"
    " of its lists."
)
_GROUP_DETAIL: Final = ("trace", "routing_trace", "base_points", "warnings")
_QUALIFIED_DETAIL: Final = ("trace", "routing_trace")
_PREPARATION_LISTS: Final = (
    "trace",
    "procedures",
    "secondary_diagnoses",
    "products",
    "stays",
)
_KEPT_PLACES: Final = 10
_INVALID, _UNDETERMINED, _POINTED_AT, _QUALIFIED = range(4)


class _Cut(NamedTuple):
    """One part to leave out; a whole group when `field` is None."""

    section: str
    row: int
    field: str | None
    size: int


def _object(value: object) -> _Json:
    return cast(_Json, value) if isinstance(value, dict) else {}


def _rows(value: object) -> list[_Json]:
    return cast(list[_Json], value) if isinstance(value, list) else []


def _size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def _cuts(section: str, row: int, holder: _Json, fields: Iterable[str]) -> list[_Cut]:
    return [
        _Cut(section, row, field, _size(value))
        for field in fields
        if (value := holder.get(field))
    ]


def _largest_first(cuts: Iterable[_Cut]) -> list[_Cut]:
    return sorted(cuts, key=lambda cut: -cut.size)


def _relevance(group: _Json, pointed_at: set[tuple[object, object]]) -> int:
    if group.get("status") == "valid":
        return _QUALIFIED
    if (group.get("catalog"), group.get("group")) in pointed_at:
        return _POINTED_AT
    return _UNDETERMINED if group.get("status") == "undetermined" else _INVALID


def _plan(answer: _Json) -> list[_Cut]:
    """Every part that may be left out, in the order it goes."""
    groups = _rows(answer.get("groups"))
    hints = _rows(answer.get("missing_codes"))
    preparation = _object(answer.get("preparation"))
    pointed_at = {
        (row.get("catalog"), row.get("group"))
        for row in (*hints, *_rows(answer.get("near_misses")))
    }
    ranks = [_relevance(group, pointed_at) for group in groups]
    places = {
        (row.get("catalog"), row.get("group")): place
        for place, row in enumerate(_rows(answer.get("ranking")))
    }
    lowest_first = sorted(
        (
            (places.get((group.get("catalog"), group.get("group")), len(places)), index)
            for index, group in enumerate(groups)
            if ranks[index] == _QUALIFIED
        ),
        reverse=True,
    )
    below = [index for place, index in lowest_first if place >= _KEPT_PLACES]
    first = [index for place, index in lowest_first if place < _KEPT_PLACES]

    def detail(rank: int) -> list[_Cut]:
        return [
            cut
            for index, group in enumerate(groups)
            if ranks[index] == rank
            for cut in _cuts("groups", index, group, _GROUP_DETAIL)
        ]

    def traces(indexes: list[int]) -> list[_Cut]:
        return [
            cut
            for index in indexes
            for cut in _cuts("groups", index, groups[index], _QUALIFIED_DETAIL)
        ]

    def whole(rank: int) -> list[_Cut]:
        return [
            _Cut("groups", index, None, _size(group))
            for index, group in enumerate(groups)
            if ranks[index] == rank
        ]

    long_lists: list[_Cut] = []
    short_lists: list[_Cut] = []
    for index, hint in enumerate(hints):
        long = len(_rows(hint.get("codes"))) > MISSING_CODES_SHOWN
        (long_lists if long else short_lists).extend(
            _cuts("missing_codes", index, hint, ("codes",))
        )
    return [
        *_largest_first([*long_lists, *detail(_INVALID)]),
        *_largest_first(detail(_UNDETERMINED)),
        *_largest_first(_cuts("preparation", 0, preparation, _PREPARATION_LISTS)),
        *_largest_first(whole(_INVALID)),
        *_largest_first(detail(_POINTED_AT)),
        *_largest_first(whole(_UNDETERMINED)),
        *traces(below),
        *(_Cut("groups", index, None, 0) for index in below),
        *traces(first),
        *_largest_first(short_lists),
        *_cuts("answer", 0, answer, ("missing_codes",)),
    ]


def _leave_out(holder: _Json, field: str) -> None:
    value = holder[field]
    if isinstance(value, list):
        holder[field] = []
        holder[f"{field}_omitted"] = len(cast(list[object], value))
    else:
        del holder[field]
        holder[f"{field}_omitted"] = 1


def _without(answer: _Json, cuts: list[_Cut]) -> _Json:
    shorter: _Json = {"omitted_note": OMITTED_NOTE, **answer}
    groups = [dict(group) for group in _rows(answer.get("groups"))]
    hints = [dict(hint) for hint in _rows(answer.get("missing_codes"))]
    preparation = dict(_object(answer.get("preparation")))
    holders = {"missing_codes": hints, "preparation": [preparation]}
    gone: set[int] = set()
    for cut in cuts:
        if cut.field is None:
            gone.add(cut.row)
        elif cut.section == "answer":
            _leave_out(shorter, cut.field)
        else:
            _leave_out(holders.get(cut.section, groups)[cut.row], cut.field)
    if "preparation" in answer:
        shorter["preparation"] = preparation
    if "missing_codes" in answer and "missing_codes_omitted" not in shorter:
        shorter["missing_codes"] = hints
    shorter["groups"] = [g for index, g in enumerate(groups) if index not in gone]
    if gone:
        named: dict[str, list[object]] = {}
        for index in sorted(gone):
            catalog, code = (
                str(groups[index].get("catalog")),
                groups[index].get("group"),
            )
            named.setdefault(catalog, []).append(code)
        shorter["groups_omitted"] = len(gone)
        shorter["groups_omitted_codes"] = named
    return shorter


def shorter_grouping(answer: _Json, fits: Callable[[_Json], bool]) -> _Json | None:
    """`answer` with as few parts left out as `fits` allows, or None if none does.

    Each cut shortens the answer, so bisection measures it a dozen times, not once per cut.
    """
    plan = _plan(answer)
    if not plan or not fits(_without(answer, plan)):
        return None
    low, high = 1, len(plan)
    while low < high:
        middle = (low + high) // 2
        if fits(_without(answer, plan[:middle])):
            high = middle
        else:
            low = middle + 1
    return _without(answer, plan[:high])
