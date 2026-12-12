import { spawn } from "node:child_process";
import { mkdtempSync, readlinkSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

// Why: the shell execs Chrome so the child's pid is Chrome's and its group id; the subshell stays in that group until node's end of fd 3 closes, then a separate session kills the group and removes the profile, so a SIGKILLed node leaves nothing behind.
const WATCHDOG = [
  'profile=$1; shift',
  '(',
  "  trap '' HUP INT TERM",
  '  while read -r _; do :; done',
  '  setsid -f sh -c \'',
  '    kill -KILL -- "-$1" 2>/dev/null',
  '    tries=0; while kill -0 -- "-$1" 2>/dev/null && [ "$tries" -lt 50 ]; do sleep 0.1; tries=$((tries + 1)); done',
  '    socket=$(readlink "$2/SingletonSocket" 2>/dev/null); rm -rf -- "$2"',
  '    case "${socket%/*}" in */org.chromium.Chromium.??????|*/com.google.Chrome.??????) rm -rf -- "${socket%/*}" ;; esac',
  '  \' chrome-cleanup "$$" "$profile"',
  '  sleep 60',
  ') <&3 >/dev/null 2>&1 &',
  'exec "$@" </dev/null 3<&-',
].join("\n");
const SIGNALS = ["SIGHUP", "SIGINT", "SIGTERM"];
const SINGLETON_DIRECTORY = /^(org\.chromium\.Chromium|com\.google\.Chrome)\.[A-Za-z0-9]{6}$/;
const live = new Set();

function onSignal(signal) {
  for (const chrome of live) chrome.abort();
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

function running(browser) {
  return browser.exitCode === null && browser.signalCode === null;
}

class ChromeProfile {
  constructor(prefix) {
    if (!/^[A-Za-z0-9-]{1,40}$/.test(prefix)) throw new Error("Chrome profile prefix is unsupported");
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
    const browser = spawn("/bin/sh", ["-c", WATCHDOG, "chrome-watchdog", this.profile, executable, ...args, `--user-data-dir=${this.profile}`], {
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
      browser.kill("SIGTERM");
      await Promise.race([exited, sleep(graceMs)]);
    }
    const exited = running(browser) ? new Promise(resolve => browser.once("exit", resolve)) : undefined;
    this.killGroup();
    if (exited) await exited;
  }

  removeProfile() {
    let singleton;
    try {
      singleton = path.dirname(readlinkSync(path.join(this.profile, "SingletonSocket")));
    } catch {
      singleton = undefined;
    }
    rmSync(this.profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
    if (singleton && path.isAbsolute(singleton) && SINGLETON_DIRECTORY.test(path.basename(singleton))) {
      rmSync(singleton, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
    }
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
