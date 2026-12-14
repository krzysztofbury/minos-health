import { spawn } from "node:child_process";
import { accessSync, constants, mkdtempSync, readlinkSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

// Why: sh execs Chrome into its own group; a watchdog in it cleans up if node dies (#414).
const WATCHDOG = [
  "profile=$1; tmp=$2; shift 2",
  "(",
  "  trap '' HUP INT TERM",
  "  while read -r _; do :; done",
  "  LC_ALL=C setsid -f sh -c '",
  "    kill -KILL \"-$1\" 2>/dev/null",
  "    tries=0",
  "    while kill -0 \"-$1\" 2>/dev/null && [ \"$tries\" -lt 50 ]; do",
  "      sleep 0.1; tries=$((tries + 1))",
  "    done",
  "    socket=$(readlink \"$2/SingletonSocket\" 2>/dev/null); rm -rf -- \"$2\"",
  "    dir=${socket%/*}; a=[A-Za-z0-9]",
  "    if [ -n \"$socket\" ] && [ \"${dir%/*}\" = \"$3\" ]; then",
  "      case ${dir##*/} in",
  "        org.chromium.Chromium.$a$a$a$a$a$a|com.google.Chrome.$a$a$a$a$a$a)",
  "          rm -rf -- \"$dir\" ;;",
  "      esac",
  "    fi",
  "  ' chrome-cleanup \"$$\" \"$profile\" \"$tmp\"",
  "  sleep 60",
  ") <&3 >/dev/null 2>&1 &",
  "exec \"$@\" </dev/null 3<&-",
].join("\n");
const SIGNALS = ["SIGHUP", "SIGINT", "SIGTERM"];
const SOCKET_DIRECTORY = /^(org\.chromium\.Chromium|com\.google\.Chrome)\.[A-Za-z0-9]{6}$/;
const live = new Set();
let setsidFound = false;

function onSignal(signal) {
  process.exit(128 + os.constants.signals[signal]);
}

function onExit() {
  for (const chrome of live) chrome.abort();
}

function track(chrome) {
  if (live.size === 0) {
    for (const signal of SIGNALS) process.on(signal, onSignal);
    process.on("exit", onExit);
  }
  live.add(chrome);
}

function untrack(chrome) {
  live.delete(chrome);
  if (live.size === 0) {
    for (const signal of SIGNALS) process.removeListener(signal, onSignal);
    process.removeListener("exit", onExit);
  }
}

function requireSetsid() {
  if (setsidFound) return;
  for (const directory of (process.env.PATH ?? "").split(path.delimiter)) {
    if (!directory) continue;
    try {
      accessSync(path.join(directory, "setsid"), constants.X_OK);
      setsidFound = true;
      return;
    } catch {
      continue;
    }
  }
  throw new Error("The Chrome launcher needs util-linux setsid on PATH");
}

function running(browser) {
  return browser.exitCode === null && browser.signalCode === null;
}

class ChromeProfile {
  constructor(prefix) {
    if (!/^[A-Za-z0-9-]{1,40}$/.test(prefix)) {
      throw new Error("Chrome profile prefix is unsupported");
    }
    track(this);
    try {
      this.profile = mkdtempSync(path.join(os.tmpdir(), prefix));
    } catch (error) {
      untrack(this);
      throw error;
    }
    this.browser = undefined;
    this.group = undefined;
  }

  start(executable, args) {
    if (this.group !== undefined) throw new Error("Chrome is already running for this profile");
    requireSetsid();
    const watchdog = ["-c", WATCHDOG, "chrome-watchdog", this.profile, path.dirname(this.profile)];
    const chrome = [executable, ...args, `--user-data-dir=${this.profile}`];
    const browser = spawn("/bin/sh", [...watchdog, ...chrome], {
      detached: true,
      stdio: ["ignore", "pipe", "pipe", "pipe"],
    });
    this.browser = browser;
    this.group = browser.pid;
    return browser;
  }

  killGroup() {
    if (this.group === undefined) return;
    try {
      process.kill(-this.group, "SIGKILL");
    } catch (error) {
      if (error.code !== "ESRCH") throw error;
    }
    this.group = undefined;
  }

  async stop(graceMs = 3000) {
    const browser = this.browser;
    if (this.group === undefined || !browser) return;
    if (running(browser)) {
      const exited = new Promise(resolve => browser.once("exit", resolve));
      const grace = new AbortController();
      browser.kill("SIGTERM");
      const timeout = sleep(graceMs, undefined, { signal: grace.signal }).catch(() => {});
      await Promise.race([exited, timeout]);
      grace.abort();
    }
    const exited = running(browser)
      ? new Promise(resolve => browser.once("exit", resolve))
      : undefined;
    this.killGroup();
    if (exited) await exited;
    this.removeSocketDirectory();
  }

  socketDirectory() {
    let socket;
    try {
      socket = readlinkSync(path.join(this.profile, "SingletonSocket"));
    } catch {
      return undefined;
    }
    if (!path.isAbsolute(socket)) return undefined;
    const directory = path.dirname(socket);
    const owned = path.dirname(directory) === path.dirname(this.profile);
    return owned && SOCKET_DIRECTORY.test(path.basename(directory)) ? directory : undefined;
  }

  removeSocketDirectory() {
    const socketDirectory = this.socketDirectory();
    if (!socketDirectory) return;
    rmSync(socketDirectory, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
    rmSync(path.join(this.profile, "SingletonSocket"), { force: true });
  }

  removeProfile() {
    this.removeSocketDirectory();
    rmSync(this.profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  }

  abort() {
    this.killGroup();
    this.removeProfile();
    untrack(this);
  }

  async close() {
    try {
      await this.stop();
    } finally {
      this.abort();
    }
  }
}

export function chromeProfile(prefix) {
  return new ChromeProfile(prefix);
}

export function launchChrome(executable, prefix, args) {
  const chrome = new ChromeProfile(prefix);
  try {
    chrome.start(executable, args);
  } catch (error) {
    chrome.abort();
    throw error;
  }
  return chrome;
}
