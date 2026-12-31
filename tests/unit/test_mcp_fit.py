import json
from typing import cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from minos.http.mcp_fit import shorter_grouping
from tests.fixtures.grouping_cuts import assert_every_cut_is_named

type Json = dict[str, object]
_DETAIL = ("trace", "routing_trace", "base_points", "warnings")


def _size(value: object) -> int:
    return len(json.dumps(value))


def _cut(answer: Json, limit: int) -> Json | None:
    return shorter_grouping(answer, lambda shorter: _size(shorter) <= limit)


def _group(code: str, status: str, nodes: int = 3, catalog: str = "1a") -> Json:
    return {
        "catalog": catalog,
        "group": code,
        "status": status,
        "trace": [{"node": node, "explanation": "x" * 40} for node in range(nodes)],
        "routing_trace": {"reason": "r" * 60},
        "base_points": {"explanation": "p" * 60},
        "warnings": [{"message": "w" * 60}],
    }


def _hint(group: str, codes: int) -> Json:
    return {
        "catalog": "1a",
        "group": group,
        "codes": [{"code": f"{n:05}", "title": "t" * 20} for n in range(codes)],
    }


def _answer(groups: list[Json], hints: list[Json] | None = None) -> Json:
    return {
        "groups": groups,
        "ranking": [
            {"catalog": group["catalog"], "group": group["group"]}
            for group in groups
            if group["status"] == "valid"
        ],
        "missing_codes": hints or [],
        "near_misses": [],
        "preparation": {"trace": [{"reason": "a" * 80}], "procedures": []},
    }


def _by_code(answer: Json) -> dict[str, Json]:
    return {str(g["group"]): g for g in cast(list[Json], answer["groups"])}


def _by_key(answer: Json) -> dict[tuple[str, str], Json]:
    return {
        (str(g["catalog"]), str(g["group"])): g
        for g in cast(list[Json], answer["groups"])
    }


def test_one_byte_over_takes_only_the_largest_part_of_a_failed_group() -> None:
    answer = _answer(
        [
            _group("SMALL", "invalid", 2),
            _group("LARGE", "invalid", 9),
            _group("OPEN", "undetermined", 20),
            _group("WON", "valid", 30),
        ]
    )

    shorter = _cut(answer, _size(answer) - 1)

    assert shorter is not None
    groups = _by_code(shorter)
    assert (groups["LARGE"]["trace"], groups["LARGE"]["trace_omitted"]) == ([], 9)
    assert [name for name in groups["LARGE"] if name.endswith("_omitted")] == [
        "trace_omitted"
    ]
    for name, original in zip(("SMALL", "OPEN", "WON"), (0, 2, 3), strict=True):
        assert groups[name] == cast(list[Json], answer["groups"])[original]


def test_a_list_longer_than_any_trace_goes_first() -> None:
    answer = _answer(
        [_group("A", "invalid"), _group("H", "invalid")],
        [_hint("H", 500), _hint("A", 5)],
    )

    shorter = _cut(answer, _size(answer) - 1)

    assert shorter is not None
    long, short = cast(list[Json], shorter["missing_codes"])
    assert (long["codes"], long["codes_omitted"]) == ([], 500)
    assert short == cast(list[Json], answer["missing_codes"])[1]
    assert all("trace_omitted" not in group for group in _by_code(shorter).values())


def test_whole_groups_are_named_by_catalog_and_those_pointed_at_stay() -> None:
    answer = _answer(
        [_group(f"G{n}", "invalid", catalog=("1a", "1ae")[n % 2]) for n in range(40)]
        + [_group("HINTED", "invalid"), _group("HINTED", "invalid", catalog="1ae")]
        + [_group("NEAR", "invalid"), _group("NEAR", "invalid", catalog="1ae")]
        + [_group("WON", "valid")],
        [_hint("HINTED", 3)],
    )
    answer["near_misses"] = [{"catalog": "1ae", "group": "NEAR"}]

    shorter = _cut(answer, 3000)

    assert shorter is not None
    assert_every_cut_is_named(shorter, answer)
    kept = _by_key(shorter)
    assert {("1a", "HINTED"), ("1ae", "NEAR"), ("1a", "WON")} <= set(kept)
    named = cast(dict[str, list[str]], shorter["groups_omitted_codes"])
    assert "HINTED" in named["1ae"]
    assert "NEAR" in named["1a"]
    assert shorter["groups_omitted"] == sum(map(len, named.values()))
    assert kept[("1a", "WON")]["trace"]


@pytest.mark.parametrize(
    "name", ["procedures", "secondary_diagnoses", "products", "stays"]
)
def test_a_long_preparation_list_goes_before_any_group(name: str) -> None:
    answer = _answer([_group("FAILED", "invalid"), _group("WON", "valid")])
    rows = [{"code": f"{n:05}", "outcome": "o" * 40} for n in range(100)]
    cast(Json, answer["preparation"])[name] = rows

    shorter = _cut(answer, _size(answer) - _size(rows) // 2)

    assert shorter is not None
    assert cast(Json, shorter["preparation"])[f"{name}_omitted"] == 100
    assert "groups_omitted" not in shorter
    assert_every_cut_is_named(shorter, answer)
    assert _by_code(shorter)["WON"]["trace"]


def test_hints_go_last_and_nothing_fits_an_impossible_bound() -> None:
    answer = _answer([_group("WON", "valid")], [_hint("WON", 3)])
    smallest = next(
        shorter
        for limit in range(_size(answer))
        if (shorter := _cut(answer, limit)) is not None
    )

    assert (smallest["missing_codes"], smallest["missing_codes_omitted"]) == ([], 1)
    assert_every_cut_is_named(smallest, answer)
    assert _cut(answer, _size(smallest) - 1) is None


def _stage(answer: Json) -> set[str]:
    """The kinds of part a shortened answer of one group per rank has lost."""
    found: set[str] = set()
    groups = _by_code(answer)
    for name in ("FAILED", "OPEN", "HINTED", "WON"):
        if name not in groups:
            found.add(f"{name} row")
        elif _lost_something(groups[name]):
            found.add(f"{name} detail")
    if _lost_something(cast(Json, answer["preparation"])):
        found.add("preparation")
    hints = cast(list[Json], answer["missing_codes"])
    if any(map(_lost_something, hints)):
        found.add("short list")
    if not hints:
        found.add("hints")
    return found


def test_parts_leave_in_stages() -> None:
    answer = _answer(
        [
            _group("FAILED", "invalid"),
            _group("OPEN", "undetermined"),
            _group("HINTED", "invalid"),
            _group("WON", "valid"),
        ],
        [_hint("HINTED", 2)],
    )
    order: list[str] = []
    for limit in range(_size(answer) - 1, 0, -1):
        if (shorter := _cut(answer, limit)) is None:
            break
        order.extend(sorted(_stage(shorter) - set(order)))

    assert order == [
        "FAILED detail",
        "OPEN detail",
        "preparation",
        "FAILED row",
        "HINTED detail",
        "OPEN row",
        "WON detail",
        "short list",
        "hints",
    ]


def test_a_failed_group_loses_every_long_part_and_a_qualified_one_keeps_points() -> (
    None
):
    answer = _answer([_group("FAILED", "invalid"), _group("WON", "valid")])
    stripped: dict[str, set[str]] = {"FAILED": set(), "WON": set()}
    for limit in range(_size(answer) - 1, 0, -1):
        if (shorter := _cut(answer, limit)) is None:
            break
        for code, group in _by_code(shorter).items():
            stripped[code] |= {
                name.removesuffix("_omitted")
                for name in group
                if name.endswith("_omitted")
            }

    assert stripped == {"FAILED": set(_DETAIL), "WON": {"trace", "routing_trace"}}


@pytest.mark.parametrize(("count", "lost"), [(10, "trace"), (11, "codes")])
def test_only_a_list_of_more_than_ten_codes_goes_with_the_failed_groups(
    count: int, lost: str
) -> None:
    hint = _hint("A", 0)
    hint["codes"] = [{"code": str(n), "title": "t" * 300} for n in range(count)]
    answer = _answer([_group("A", "invalid", 20)], [hint])

    shorter = _cut(answer, _size(answer) - 1)

    assert shorter is not None
    group = _by_code(shorter)["A"]
    kept = cast(list[Json], shorter["missing_codes"])[0]
    assert ("trace_omitted" in group, "codes_omitted" in kept) == (
        lost == "trace",
        lost == "codes",
    )


def test_qualifying_groups_follow_the_ranking_and_its_first_ten_stay() -> None:
    keys = [(catalog, f"G{n:02}") for catalog in ("1a", "1ae") for n in range(13)]
    answer = _answer([_group(code, "valid", catalog=catalog) for catalog, code in keys])
    # Why: the ranking, not the group order, says which count most; two catalogs share codes.
    ranked = [*keys[13:], *keys[:13]]
    answer["ranking"] = [{"catalog": c, "group": code} for c, code in ranked]
    seen_without_rows = False
    for limit in range(_size(answer) - 1, 0, -97):
        if (shorter := _cut(answer, limit)) is None:
            break
        kept = _by_key(shorter)
        traced = [key for key in ranked if key in kept and kept[key]["trace"]]
        assert traced == ranked[: len(traced)]
        rows = [key for key in ranked if key in kept]
        assert rows == ranked[: len(rows)]
        assert len(rows) >= 10
        if len(rows) < len(ranked):
            seen_without_rows = True
            assert len(traced) <= 10
            assert_every_cut_is_named(shorter, answer)
        if len(rows) > 10:
            assert len(traced) >= 10

    assert seen_without_rows


_STATUSES = st.sampled_from(["valid", "invalid", "undetermined"])


@st.composite
def _answers(draw: st.DrawFn) -> Json:
    shapes = draw(
        st.lists(st.tuples(_STATUSES, st.integers(0, 12)), min_size=1, max_size=12)
    )
    groups = [
        _group(f"G{n}", status, nodes) for n, (status, nodes) in enumerate(shapes)
    ]
    for group in groups[::2]:
        group.update(warnings=[], routing_trace=None)
    named = st.sampled_from([str(group["group"]) for group in groups])
    hints = draw(st.lists(st.builds(_hint, named, st.integers(0, 40)), max_size=3))
    answer = _answer(groups, hints)
    answer["near_misses"] = [
        {"catalog": "1a", "group": code} for code in draw(st.lists(named, max_size=2))
    ]
    return answer


def _lost_something(group: Json) -> bool:
    return any(name.endswith("_omitted") for name in group)


def _has_detail(group: Json) -> bool:
    return any(group.get(name) for name in _DETAIL)


@settings(deadline=None)
@given(_answers(), st.integers(100, 20_000))
def test_what_is_left_out_fits_is_counted_and_spares_what_decides(
    answer: Json, limit: int
) -> None:
    shorter = _cut(answer, limit)
    if shorter is None:
        return

    assert _size(shorter) <= limit
    assert_every_cut_is_named(shorter, answer)
    pointed_at = {
        str(row["group"])
        for key in ("missing_codes", "near_misses")
        for row in cast(list[Json], answer[key])
    }
    decides = {
        str(g["group"])
        for g in cast(list[Json], answer["groups"])
        if g["status"] == "valid" or g["group"] in pointed_at
    }
    kept = _by_code(shorter)
    assert decides <= set(kept)
    others = [group for code, group in kept.items() if code not in decides]
    if any(_lost_something(kept[code]) for code in decides):
        assert not any(_has_detail(group) for group in others)
    if any(
        _lost_something(group) for group in others if group["status"] == "undetermined"
    ):
        assert not any(
            _has_detail(group) for group in others if group["status"] == "invalid"
        )


@settings(deadline=None)
@given(_answers(), st.integers(100, 20_000), st.integers(0, 5_000))
def test_a_larger_bound_never_leaves_out_more(
    answer: Json, limit: int, more: int
) -> None:
    tight, loose = _cut(answer, limit), _cut(answer, limit + more)

    if tight is not None:
        assert loose is not None
        assert _size(loose) >= _size(tight)
