import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO, cast

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "tests/browser/launch-chrome.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    NODE is None or shutil.which("setsid") is None or sys.platform != "linux",
    reason="The Chrome launcher needs Node and util-linux setsid on Linux",
)

FAKE_CHROME = """#!/bin/sh
for arg; do case $arg in --user-data-dir=*) profile=${arg#--user-data-dir=} ;; esac; done
sleep 300 &
echo "$$ $!" > "$profile/pids.tmp" && mv "$profile/pids.tmp" "$profile/pids"
exec sleep 300
"""

DRIVER = """import { readFile } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { launchChrome } from "LAUNCHER";
const [, , executable, mode] = process.argv;
const chrome = launchChrome(executable, "probe-", ["--headless=new"]);
try {
  let pids;
  for (let attempt = 0; attempt < 400 && !pids; attempt++) {
    try { pids = (await readFile(`${chrome.profile}/pids`, "utf8")).trim(); } catch { await sleep(25); }
  }
  console.log(JSON.stringify({ profile: chrome.profile, pids: pids.split(" ").map(Number) }));
  if (mode !== "wait") await new Promise(resolve => process.stdin.once("data", () => { process.stdin.destroy(); resolve(); }));
  if (mode === "throw") throw new Error("check failed");
  if (mode === "wait") await sleep(60000);
} finally {
  await chrome.close();
}
"""


def _in_group(pid: int, group: int) -> bool:
    try:
        return os.getpgid(pid) == group
    except ProcessLookupError:
        return False


def _leftovers(pids: list[int], profile: Path, tmpdir: Path) -> list[str]:
    alive = [str(pid) for pid in pids if _in_group(pid, pids[0])]
    return (
        alive
        + [entry.name for entry in tmpdir.iterdir()]
        + ([str(profile)] if profile.exists() else [])
    )


@pytest.mark.parametrize(
    ("mode", "signal_number", "exit_code"),
    [
        ("wait", signal.SIGTERM, 128 + signal.SIGTERM),
        ("wait", signal.SIGINT, 128 + signal.SIGINT),
        ("wait", signal.SIGHUP, 128 + signal.SIGHUP),
        ("wait", signal.SIGKILL, -signal.SIGKILL),
        ("throw", None, 1),
        ("finish", None, 0),
    ],
    ids=["sigterm", "sigint", "sighup", "sigkill", "thrown-error", "finished"],
)
def test_chrome_and_its_profile_end_with_node(
    tmp_path: Path, mode: str, signal_number: signal.Signals | None, exit_code: int
) -> None:
    assert NODE is not None
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    fake = tmp_path / "chrome"
    _ = fake.write_text(FAKE_CHROME)
    fake.chmod(0o755)
    driver = tmp_path / "driver.mjs"
    _ = driver.write_text(DRIVER.replace("LAUNCHER", LAUNCHER.as_uri()))
    node: subprocess.Popen[str] = subprocess.Popen(
        [NODE, str(driver), str(fake), mode],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "TMPDIR": str(tmpdir)},
        start_new_session=True,
    )
    pids: list[int] = []
    try:
        assert node.stdout is not None
        readable, _, _ = select.select([node.stdout], [], [], 15)
        assert readable, "the driver never reported a running browser"
        line = cast(TextIO, node.stdout).readline()
        ready = cast(dict[str, object], json.loads(line))
        pids = [int(pid) for pid in cast(list[int], ready["pids"])]
        profile = Path(str(ready["profile"]))
        assert profile.parent == tmpdir and profile.name.startswith("probe-")
        assert all(_in_group(pid, pids[0]) for pid in pids)
        if signal_number is not None:
            node.send_signal(signal_number)
        else:
            assert node.stdin is not None
            _ = node.stdin.write("go\n")
            node.stdin.flush()
        assert node.wait(timeout=15) == exit_code
        deadline = time.monotonic() + 10
        while _leftovers(pids, profile, tmpdir) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _leftovers(pids, profile, tmpdir) == []
    finally:
        if node.poll() is None:
            node.kill()
            _ = node.wait(timeout=5)
        if pids and _in_group(pids[0], pids[0]):
            os.killpg(pids[0], signal.SIGKILL)
