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
case $FAKE_SOCKET_DIR in
  chromium) socket_dir=$(mktemp -d "$TMPDIR/org.chromium.Chromium.XXXXXX") ;;
  google) socket_dir=$(mktemp -d "$TMPDIR/com.google.Chrome.XXXXXX") ;;
  elsewhere) socket_dir=$FAKE_ELSEWHERE/org.chromium.Chromium.abc123; mkdir "$socket_dir" ;;
  *) socket_dir=$TMPDIR/$FAKE_SOCKET_DIR; mkdir "$socket_dir" ;;
esac
: > "$socket_dir/SingletonSocket"
ln -s "$socket_dir/SingletonSocket" "$profile/SingletonSocket"
sleep 300 &
echo "$$ $!" > "$profile/pids.tmp" && mv "$profile/pids.tmp" "$profile/pids"
exec sleep 300
"""

DRIVER = """import { existsSync, readFileSync, readlinkSync, writeSync } from "node:fs";
import { readFile, rm } from "node:fs/promises";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { launchChrome } from "LAUNCHER";
const [, , executable, mode] = process.argv;
const go = () => new Promise(resolve => process.stdin.once("data", () => {
  process.stdin.destroy();
  resolve();
}));
const report = value => writeSync(1, JSON.stringify(value) + "\\n");
const alive = pid => {
  try {
    const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
    return !"ZX".includes(stat[stat.lastIndexOf(")") + 2]);
  } catch {
    return false;
  }
};
const chrome = launchChrome(executable, "probe-", ["--headless=new"]);
const browserPids = async () => {
  for (let attempt = 0; attempt < 400; attempt++) {
    try {
      return (await readFile(`${chrome.profile}/pids`, "utf8")).trim().split(" ").map(Number);
    } catch {
      await sleep(25);
    }
  }
  throw new Error("fake Chrome never started");
};
const pids = await browserPids();
const socket = path.dirname(readlinkSync(path.join(chrome.profile, "SingletonSocket")));
process.on("exit", () => {
  const pause = new Int32Array(new SharedArrayBuffer(4));
  for (let attempt = 0; attempt < 100 && pids.some(alive); attempt++) Atomics.wait(pause, 0, 0, 10);
  report({
    profile_left: existsSync(chrome.profile),
    socket_left: existsSync(socket),
    pids_left: pids.filter(alive),
  });
});
console.log(JSON.stringify({ profile: chrome.profile, socket, pids }));
if (mode === "exit") {
  await go();
  process.exit(7);
}
if (mode === "uncaught") {
  await go();
  throw new Error("check failed outside any finally");
}
try {
  if (mode !== "wait") await go();
  if (mode === "throw") throw new Error("check failed");
  if (mode === "restart") {
    await chrome.stop();
    report({ after_stop_socket_left: existsSync(socket) });
    await rm(path.join(chrome.profile, "pids"));
    chrome.start(executable, ["--headless=new"]);
    await browserPids();
  }
  if (mode === "wait") await sleep(60000);
} finally {
  await chrome.close();
}
"""

CASES = {
    "sigterm": ("wait", signal.SIGTERM, 128 + signal.SIGTERM, "chromium"),
    "sigint": ("wait", signal.SIGINT, 128 + signal.SIGINT, "chromium"),
    "sighup": ("wait", signal.SIGHUP, 128 + signal.SIGHUP, "chromium"),
    "sigkill": ("wait", signal.SIGKILL, -signal.SIGKILL, "chromium"),
    "thrown-error": ("throw", None, 1, "chromium"),
    "finished": ("finish", None, 0, "chromium"),
    "uncaught-error-no-finally": ("uncaught", None, 1, "chromium"),
    "process-exit-no-finally": ("exit", None, 7, "chromium"),
    "stop-then-start": ("restart", None, 0, "chromium"),
    "sigterm-google-socket": ("wait", signal.SIGTERM, 128 + signal.SIGTERM, "google"),
    "sigkill-google-socket": ("wait", signal.SIGKILL, -signal.SIGKILL, "google"),
    "sigterm-foreign-socket": ("wait", signal.SIGTERM, 128 + signal.SIGTERM, "keep-me"),
    "sigkill-foreign-socket": ("wait", signal.SIGKILL, -signal.SIGKILL, "keep-me"),
    "sigterm-near-miss-socket": (
        "wait",
        signal.SIGTERM,
        128 + signal.SIGTERM,
        "org.chromium.Chromium.toolong",
    ),
    "sigkill-near-miss-socket": (
        "wait",
        signal.SIGKILL,
        -signal.SIGKILL,
        "org.chromium.Chromium.toolong",
    ),
    "sigterm-too-short-socket": (
        "wait",
        signal.SIGTERM,
        128 + signal.SIGTERM,
        "org.chromium.Chromium.abc12",
    ),
    "sigkill-too-short-socket": (
        "wait",
        signal.SIGKILL,
        -signal.SIGKILL,
        "org.chromium.Chromium.abc12",
    ),
    "sigterm-non-alphanumeric-socket": (
        "wait",
        signal.SIGTERM,
        128 + signal.SIGTERM,
        "org.chromium.Chromium.ab-d12",
    ),
    "sigkill-non-alphanumeric-socket": (
        "wait",
        signal.SIGKILL,
        -signal.SIGKILL,
        "org.chromium.Chromium.ab-d12",
    ),
    "sigterm-non-ascii-socket": (
        "wait",
        signal.SIGTERM,
        128 + signal.SIGTERM,
        "org.chromium.Chromium.abcd\N{LATIN SMALL LETTER E WITH ACUTE}1",
    ),
    "sigkill-non-ascii-socket": (
        "wait",
        signal.SIGKILL,
        -signal.SIGKILL,
        "org.chromium.Chromium.abcd\N{LATIN SMALL LETTER E WITH ACUTE}1",
    ),
    "sigterm-google-too-short-socket": (
        "wait",
        signal.SIGTERM,
        128 + signal.SIGTERM,
        "com.google.Chrome.abc12",
    ),
    "sigkill-google-too-short-socket": (
        "wait",
        signal.SIGKILL,
        -signal.SIGKILL,
        "com.google.Chrome.abc12",
    ),
    "sigterm-socket-in-other-directory": (
        "wait",
        signal.SIGTERM,
        128 + signal.SIGTERM,
        "elsewhere",
    ),
    "sigkill-socket-in-other-directory": (
        "wait",
        signal.SIGKILL,
        -signal.SIGKILL,
        "elsewhere",
    ),
}


def _in_group(pid: int, group: int) -> bool:
    try:
        return os.getpgid(pid) == group
    except ProcessLookupError:
        return False


def _leftovers(
    pids: list[int], profile: Path, socket: Path, tmpdir: Path, decoy: bool
) -> list[str]:
    alive = [str(pid) for pid in pids if _in_group(pid, pids[0])]
    entries = [entry for entry in tmpdir.iterdir() if not (decoy and entry == socket)]
    paths = [
        path
        for path in (profile, socket)
        if path.exists() and not (decoy and path == socket)
    ]
    return alive + [str(entry) for entry in entries + paths]


@pytest.mark.parametrize(
    ("mode", "signal_number", "exit_code", "socket_dir"),
    CASES.values(),
    ids=CASES.keys(),
)
def test_chrome_its_profile_and_socket_directory_end_with_node(
    tmp_path: Path,
    mode: str,
    signal_number: signal.Signals | None,
    exit_code: int,
    socket_dir: str,
) -> None:
    decoy = socket_dir not in {"chromium", "google"}
    assert NODE is not None
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    fake = tmp_path / "chrome"
    _ = fake.write_text(FAKE_CHROME)
    fake.chmod(0o755)
    driver = tmp_path / "driver.mjs"
    _ = driver.write_text(DRIVER.replace("LAUNCHER", LAUNCHER.as_uri()))
    environment = {
        **os.environ,
        "TMPDIR": str(tmpdir),
        "FAKE_SOCKET_DIR": socket_dir,
        "FAKE_ELSEWHERE": str(elsewhere),
    }
    node: subprocess.Popen[str] = subprocess.Popen(
        [NODE, str(driver), str(fake), mode],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
        start_new_session=True,
    )
    pids: list[int] = []
    try:
        assert node.stdout is not None
        stdout = cast(TextIO, node.stdout)
        readable, _, _ = select.select([stdout], [], [], 15)
        assert readable, "the driver never reported a running browser"
        ready = cast(dict[str, object], json.loads(stdout.readline()))
        pids = [int(pid) for pid in cast(list[int], ready["pids"])]
        profile = Path(str(ready["profile"]))
        socket = Path(str(ready["socket"]))
        assert profile.parent == tmpdir and profile.name.startswith("probe-")
        assert all(_in_group(pid, pids[0]) for pid in pids)
        assert socket.is_dir()
        started = time.monotonic()
        if signal_number is not None:
            node.send_signal(signal_number)
        else:
            assert node.stdin is not None
            _ = node.stdin.write("go\n")
            node.stdin.flush()
        assert node.wait(timeout=15) == exit_code
        if mode == "finish":
            assert time.monotonic() - started < 1.0, "node outlived close()"
        reports = [
            json.loads(line) for line in stdout.read().splitlines() if "_left" in line
        ]
        if signal_number == signal.SIGKILL:
            assert reports == []
        else:
            no_pids: list[int] = []
            final = {"profile_left": False, "socket_left": decoy, "pids_left": no_pids}
            stopped = [{"after_stop_socket_left": False}] if mode == "restart" else []
            assert reports == [*stopped, final]
            assert not profile.exists()
            assert socket.exists() == decoy
        deadline = time.monotonic() + 10
        while (
            _leftovers(pids, profile, socket, tmpdir, decoy)
            and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        assert _leftovers(pids, profile, socket, tmpdir, decoy) == []
        if decoy:
            assert (socket / "SingletonSocket").exists()
    finally:
        if node.poll() is None:
            node.kill()
            _ = node.wait(timeout=5)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_launch_refuses_to_start_chrome_without_setsid(tmp_path: Path) -> None:
    assert NODE is not None
    node_directory = Path(NODE).parent
    if (node_directory / "setsid").exists():
        pytest.skip("setsid sits beside node, so PATH cannot hide it")
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    fake = tmp_path / "chrome"
    _ = fake.write_text(FAKE_CHROME)
    fake.chmod(0o755)
    driver = tmp_path / "driver.mjs"
    _ = driver.write_text(DRIVER.replace("LAUNCHER", LAUNCHER.as_uri()))
    completed = subprocess.run(
        [NODE, str(driver), str(fake), "finish"],
        capture_output=True,
        text=True,
        env={"PATH": str(node_directory), "TMPDIR": str(tmpdir)},
        timeout=15,
        check=False,
    )
    assert completed.returncode == 1
    assert "needs util-linux setsid" in completed.stderr
    assert list(tmpdir.iterdir()) == []
