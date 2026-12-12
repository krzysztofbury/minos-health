from scripts.evaluate_icd10_names import gate_failures, rank, right


def test_a_category_label_accepts_its_subcodes_but_a_subcode_only_itself() -> None:
    assert right("J84.1", ["J84"])
    assert right("I26.9", ["I26.9", "I26"])
    assert not right("I26.0", ["I26.9"])
    assert not right("J841", ["J84"])


def test_the_rank_is_the_first_right_code_and_a_group_row_never_counts() -> None:
    assert rank([None, "K25.9", "K27.9"], ["K27.9", "K27"]) == 3
    assert rank(["K25.9"], ["K27"]) is None


def summary(first: float, top5: float) -> dict[str, object]:
    return {"high_and_medium": {"first": {"share": first}, "top5": {"share": top5}}}


def test_each_floor_is_reported_by_name() -> None:
    assert gate_failures(summary(0.49, 0.73), summary(0.0, 0.74)) == []
    assert gate_failures(summary(0.48, 0.72), summary(0.0, 0.73)) == [
        "top5",
        "first",
        "held_out_top5",
    ]
