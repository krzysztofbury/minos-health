import shutil
from pathlib import Path

import pytest

from scripts import build_catalog_assets

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for asset in build_catalog_assets.ASSETS:
        vendor = "apps/web/vendor/"
        for name in (
            vendor + asset.library,
            vendor + asset.license,
            asset.source,
            asset.output,
        ):
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            _ = shutil.copyfile(ROOT / name, target)
    monkeypatch.setattr(build_catalog_assets, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["build_catalog_assets.py", "--check"])
    return tmp_path


def test_the_served_scripts_match_the_reviewed_copies(copy: Path) -> None:
    build_catalog_assets.main()
    for asset in build_catalog_assets.ASSETS:
        served = (copy / asset.output).read_bytes()
        for name in (asset.library, asset.license):
            assert (copy / "apps/web/vendor" / name).read_bytes() in served


@pytest.mark.parametrize(
    "changed",
    [
        name
        for asset in build_catalog_assets.ASSETS
        for name in (
            "apps/web/vendor/" + asset.library,
            "apps/web/vendor/" + asset.license,
            asset.source,
            asset.output,
        )
    ],
)
def test_one_added_byte_fails_the_check(copy: Path, changed: str) -> None:
    target = copy / changed
    _ = target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(SystemExit, match=r"differs from the reviewed copy|is stale"):
        build_catalog_assets.main()


def test_a_missing_served_file_fails_the_check(copy: Path) -> None:
    (copy / build_catalog_assets.ASSETS[1].output).unlink()
    with pytest.raises(SystemExit, match=r"plausible-init\.js is stale"):
        build_catalog_assets.main()


@pytest.mark.parametrize(
    "name",
    [build_catalog_assets.ASSETS[1].library, build_catalog_assets.ASSETS[1].license],
)
def test_a_rebuild_refuses_an_unreviewed_tracker_and_keeps_the_served_file(
    copy: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr("sys.argv", ["build_catalog_assets.py"])
    tracker = build_catalog_assets.ASSETS[1]
    served = (copy / tracker.output).read_bytes()
    vendored = copy / "apps/web/vendor" / name
    _ = vendored.write_bytes(vendored.read_bytes() + b"fetch('https://example.org');")
    with pytest.raises(SystemExit, match=name):
        build_catalog_assets.main()
    assert (copy / tracker.output).read_bytes() == served
