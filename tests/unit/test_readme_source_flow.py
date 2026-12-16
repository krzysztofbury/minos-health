from pathlib import Path

import pytest

from minos.domain import source_flow
from minos.domain.source_flow import (
    PUBLISHERS,
    SERVED_OUTPUTS,
    WATCHERS,
    PublisherDefinition,
    WatcherDefinition,
    WatcherSchedule,
)
from scripts import readme_source_flow

_ROOT = Path(__file__).resolve().parents[2]


def _readme_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    readme = tmp_path / "README.md"
    _ = readme.write_text(
        (_ROOT / "README.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(readme_source_flow, "README", readme)
    assert readme_source_flow.main(["check"]) == 0
    return readme


def _patch(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    monkeypatch.setattr(source_flow, name, value)
    monkeypatch.setattr(readme_source_flow, name, value)


def test_readme_diagram_matches_the_flow_definition() -> None:
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")

    assert readme_source_flow.readme_block(readme) == readme_source_flow.render_block()


def test_check_fails_when_a_watcher_schedule_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = _readme_copy(tmp_path, monkeypatch)
    moved = tuple(
        WatcherDefinition(item.watcher_id, (WatcherSchedule("scheduled", "0 6 * * *"),))
        if item.watcher_id == "baw"
        else item
        for item in WATCHERS
    )
    _patch(monkeypatch, "WATCHERS", moved)

    assert readme_source_flow.main(["check"]) == 1


def test_check_fails_when_the_processor_timer_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = _readme_copy(tmp_path, monkeypatch)
    _patch(monkeypatch, "DATA_UPDATE_ON_CALENDAR", "*-*-* 02,08,14,20:30:00")

    assert readme_source_flow.main(["check"]) == 1


def test_check_fails_when_a_publisher_moves_to_another_watcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = _readme_copy(tmp_path, monkeypatch)
    moved = tuple(
        PublisherDefinition(
            item.publisher_id,
            item.institution,
            item.system,
            item.official_url,
            "rsk",
            item.takes,
        )
        if item.publisher_id == "dane_gov"
        else item
        for item in PUBLISHERS
    )
    _patch(monkeypatch, "PUBLISHERS", moved)

    assert readme_source_flow.main(["check"]) == 1


def test_check_fails_when_a_publisher_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = _readme_copy(tmp_path, monkeypatch)
    _patch(monkeypatch, "PUBLISHERS", PUBLISHERS[:-1])

    assert readme_source_flow.main(["check"]) == 1


def test_check_fails_when_the_readme_block_is_edited_by_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    readme = _readme_copy(tmp_path, monkeypatch)
    text = readme.read_text(encoding="utf-8")
    assert "  watcher_nfz --> data_update\n" in text
    _ = readme.write_text(
        text.replace("watcher_nfz --> data_update\n", "", 1), encoding="utf-8"
    )

    assert readme_source_flow.main(["check"]) == 1


def test_check_fails_without_markers_and_write_refuses_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    readme = _readme_copy(tmp_path, monkeypatch)
    _ = readme.write_text("# Minos\n", encoding="utf-8")

    assert readme_source_flow.main(["check"]) == 1
    with pytest.raises(readme_source_flow.FlowLabelError):
        _ = readme_source_flow.main(["write"])


def test_write_replaces_only_the_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    readme = tmp_path / "README.md"
    stale = (
        f"before\n{readme_source_flow.BEGIN}\nstale\n{readme_source_flow.END}\nafter\n"
    )
    _ = readme.write_text(stale, encoding="utf-8")
    monkeypatch.setattr(readme_source_flow, "README", readme)

    assert readme_source_flow.main(["write"]) == 0
    assert readme.read_text(encoding="utf-8") == (
        f"before\n{readme_source_flow.render_block()}\nafter\n"
    )
    assert readme_source_flow.main(["check"]) == 0


def test_every_flow_id_has_exactly_one_english_label() -> None:
    assert set(readme_source_flow.PUBLISHER_SYSTEMS) == {
        item.publisher_id for item in PUBLISHERS
    }
    assert set(readme_source_flow.WATCHER_LABELS) == {
        item.watcher_id for item in WATCHERS
    }
    assert set(readme_source_flow.RUN_MODE_LABELS) == {
        schedule.run_mode for item in WATCHERS for schedule in item.schedules
    }
    assert set(readme_source_flow.OUTPUT_LABELS) == {
        item.output_id for item in SERVED_OUTPUTS
    }


def test_an_unlabelled_publisher_fails_the_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extra = PublisherDefinition("new", "Instytucja", "system", "https://x/", "nfz", "x")
    _patch(monkeypatch, "PUBLISHERS", (*PUBLISHERS, extra))

    with pytest.raises(readme_source_flow.FlowLabelError, match="'new'"):
        _ = readme_source_flow.render_block()


def test_diagram_carries_no_addresses_or_internal_paths() -> None:
    block = readme_source_flow.render_block()

    for forbidden in ("://", "/var/", "/opt/", "/etc/", "r2", "sqlite"):
        assert forbidden not in block.lower()


def test_label_text_cannot_break_out_of_its_mermaid_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quoted = tuple(
        PublisherDefinition(
            item.publisher_id,
            'Fundusz "<b>Zdrowia</b>"',
            item.system,
            item.official_url,
            item.watcher_id,
            item.takes,
        )
        if item.publisher_id == "rsk"
        else item
        for item in PUBLISHERS
    )
    _patch(monkeypatch, "PUBLISHERS", quoted)

    line = next(
        line
        for line in readme_source_flow.render_block().splitlines()
        if line.strip().startswith("publisher_rsk[")
    )
    assert line == (
        '    publisher_rsk["Fundusz #quot;#lt;b#gt;Zdrowia#lt;/b#gt;#quot;'
        '<br/>Coding Systems Register (RSK)"]'
    )
