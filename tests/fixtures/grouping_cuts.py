"""Checking a shortened grouping answer against the whole one (#573)."""

from typing import cast

type Json = dict[str, object]


def _restored(shorter: Json, whole: Json) -> Json:
    """`shorter` with each part it counts as left out put back from `whole`.

    Fails on a wrong count; a part left out without a count stays missing.
    """
    restored = dict(shorter)
    for key, value in shorter.items():
        if not key.endswith("_omitted"):
            continue
        name = key.removesuffix("_omitted")
        left_out = whole[name]
        expected = len(cast(list[object], left_out)) if type(left_out) is list else 1
        assert value == expected > 0, (name, value, expected)
        assert not restored.get(name), name
        restored[name] = left_out
        del restored[key]
    return restored


def assert_every_cut_is_named(shorter: Json, whole: Json) -> None:
    """The shortened answer is the whole one, except for parts it names with counts."""
    answer = dict(shorter)
    _ = answer.pop("omitted_note", None)
    named = cast(dict[str, list[str]], answer.pop("groups_omitted_codes", {}))
    gone = {(catalog, code) for catalog, codes in named.items() for code in codes}
    groups = cast(list[Json], whole["groups"])
    expected = [g for g in groups if (g["catalog"], g["group"]) not in gone]
    assert len(groups) - len(expected) == len(gone)
    assert answer.pop("groups_omitted", 0) == len(gone)
    answer["groups"] = [
        _restored(group, original)
        for group, original in zip(
            cast(list[Json], answer["groups"]), expected, strict=True
        )
    ]
    if "missing_codes_omitted" in answer:
        answer = _restored(answer, whole)
    elif "missing_codes" in whole:
        answer["missing_codes"] = [
            _restored(hint, original)
            for hint, original in zip(
                cast(list[Json], answer["missing_codes"]),
                cast(list[Json], whole["missing_codes"]),
                strict=True,
            )
        ]
    if "preparation" in whole:
        answer["preparation"] = _restored(
            cast(Json, answer["preparation"]), cast(Json, whole["preparation"])
        )
    assert answer == {**whole, "groups": expected}
