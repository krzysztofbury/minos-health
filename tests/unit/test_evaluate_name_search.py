from scripts.evaluate_name_search import (
    GATE_FIRST,
    GATE_HELD_OUT_TOP5,
    GATE_NON_HOSPITAL_WITH_GROUPS,
    GATE_TOP5,
    gate_failures,
)


def summary(top5: float, first: float, leaking: int) -> dict[str, dict[str, object]]:
    return {
        "high_and_medium": {
            "group_top5": {"share": top5},
            "group_first": {"share": first},
        },
        "non_hospital_names": {"with_groups": leaking},
    }


def test_a_report_at_every_floor_passes() -> None:
    overall = summary(GATE_TOP5, GATE_FIRST, GATE_NON_HOSPITAL_WITH_GROUPS)
    assert gate_failures(overall, summary(GATE_HELD_OUT_TOP5, 0.0, 0)) == []


def test_each_floor_fails_on_its_own() -> None:
    held = summary(GATE_HELD_OUT_TOP5, 0.0, 0)
    assert gate_failures(summary(GATE_TOP5 - 0.01, GATE_FIRST, 0), held) == [
        "group_top5"
    ]
    assert gate_failures(summary(GATE_TOP5, GATE_FIRST - 0.01, 0), held) == [
        "group_first"
    ]
    assert gate_failures(
        summary(GATE_TOP5, GATE_FIRST, GATE_NON_HOSPITAL_WITH_GROUPS + 1), held
    ) == ["non_hospital_names_with_groups"]
    assert gate_failures(
        summary(GATE_TOP5, GATE_FIRST, 0), summary(GATE_HELD_OUT_TOP5 - 0.01, 0.0, 0)
    ) == ["held_out_group_top5"]


def test_a_half_without_labelled_names_fails_its_floor() -> None:
    held = summary(0.0, 0.0, 0)
    held["high_and_medium"]["group_top5"] = {"share": None}
    assert gate_failures(summary(1.0, 1.0, 0), held) == ["held_out_group_top5"]
