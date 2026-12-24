import tomllib
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[2]
SERVER_ONLY = {"apscheduler", "backoff", "boto3", "botocore"}


def test_the_phone_pins_the_locked_closure_of_the_engine() -> None:
    lines = (ROOT / "apps/mobile/android/app/requirements.txt").read_text().splitlines()
    pinned = dict(
        line.split("==") for line in lines if line and not line.startswith("#")
    )
    lock = cast(dict[str, object], tomllib.loads((ROOT / "uv.lock").read_text()))
    packages = {
        cast(str, package["name"]): package
        for package in cast(list[dict[str, object]], lock["package"])
    }
    needed: set[str] = set()
    waiting = ["minos-health", "fastapi", "python-multipart", "tzdata"]
    while waiting:
        name = waiting.pop()
        if name in needed | SERVER_ONLY:
            continue
        needed.add(name)
        dependencies = packages[name].get("dependencies", [])
        waiting += [
            cast(str, dependency["name"])
            for dependency in cast(list[dict[str, object]], dependencies)
            if "marker" not in dependency
        ]
    locked = {name: cast(str, packages[name]["version"]) for name in needed}
    assert pinned == locked
