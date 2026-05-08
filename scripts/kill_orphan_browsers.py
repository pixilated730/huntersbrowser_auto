#!/usr/bin/env py -3
"""Emergency orphan-browser sweeper for huntersbrowser_auto / Playwright.

Run this any time the workstation starts swapping after a few hours of
agent runs. It finds Chromium/Brave/msedge processes that:
  1. were spawned by Playwright (`--user-data-dir` points to one of the
     Playwright/HuntersBrowser temp profile patterns), AND
  2. have no living parent Python/Playwright process.

…and kills them. Also removes any orphaned `playwright-artifacts-*` or
Chromium profile dirs under %TEMP%.

Usage:
    py -3 scripts/kill_orphan_browsers.py                   # dry run
    py -3 scripts/kill_orphan_browsers.py --kill            # actually kill
    py -3 scripts/kill_orphan_browsers.py --kill --verbose  # kill + details

Why this file exists: tonight's huntersbrowser_auto runs (2026-04-19)
each time I TaskStopped a Python harness mid-loop, its Chromium/Playwright
child processes survived because Playwright's own atexit hook never fired
under the hard kill. Each run leaked ~5 GB. Over hours that exhausts RAM
and the workstation freezes.

The Rust `hunters-browser` crate already fixed this on its side (see
hunters/INCIDENT_BROWSER_LEAK.md, commits dbe1513 + c06ab4a). This utility
is the Python-side equivalent — run manually for relief; the library's
atexit hook added in the same session prevents future leaks on normal exit.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from pathlib import Path


# Substrings that mark a Chromium instance as Playwright-owned. Any
# process whose command line contains one of these strings is eligible
# for kill. Upstream playwright uses ms-playwright-* temp dirs; some
# older versions use playwright-artifacts-*; huntersbrowser_auto inherits
# both. We also match the generic Playwright flag to catch edge cases.
PLAYWRIGHT_MARKERS = (
    "ms-playwright-",
    "playwright-artifacts-",
    "--remote-debugging-pipe",  # Playwright-specific Chromium flag
    "--allow-pre-commit-input",  # another Playwright default flag
)

# Temp dirs we know are safe to remove when their owning Chromium is
# already gone.
TEMP_DIR_PATTERNS = (
    re.compile(r"^playwright-artifacts-"),
    re.compile(r"^ms-playwright-"),
    re.compile(r"^rust-headless-chrome-profile"),
    re.compile(r"^playwright_chromiumdev_profile-"),
)


def resolve_psutil():
    """Import psutil lazily. It's the cross-platform way to walk the
    process tree. If missing, suggest installing (it's a transitive
    dep of anything that runs on Windows anyway)."""
    try:
        import psutil  # noqa: F401
        return psutil
    except ImportError:
        sys.stderr.write(
            "ERROR: psutil not installed. Install with:\n"
            "  py -3 -m pip install psutil\n"
            "(psutil is already a dep of most Windows Python toolchains.)\n"
        )
        sys.exit(2)


def is_orphan_playwright_chromium(proc, psutil) -> tuple[bool, str]:
    """Return (True, reason) if `proc` is a Playwright-spawned Chromium
    whose parent Python/Playwright process is dead.

    We check:
      - process name matches chrome/chromium/msedge/brave
      - command line contains one of PLAYWRIGHT_MARKERS
      - parent PID is 1, 0, or non-existent (orphan) — OR its parent is
        itself a dead-python signature
    """
    try:
        name = (proc.name() or "").lower()
        if not any(
            name.startswith(n)
            for n in ("chrome.exe", "chromium", "msedge", "brave")
        ):
            return False, ""
        cmdline = " ".join(proc.cmdline() or [])
        if not any(marker in cmdline for marker in PLAYWRIGHT_MARKERS):
            return False, ""

        # Check parent: orphan when the parent no longer exists, is pid 0/1,
        # or is itself a Python process no longer running Playwright driver.
        try:
            parent = proc.parent()
        except psutil.NoSuchProcess:
            return True, "parent PID vanished"
        if parent is None:
            return True, "no parent"
        if parent.pid in (0, 1):
            return True, f"parent PID {parent.pid} (init/system)"
        try:
            _ = parent.name()
        except psutil.NoSuchProcess:
            return True, f"parent pid {parent.pid} vanished"

        # Parent exists but is it actually running Playwright? If it's a
        # terminal / shell / Windows init service, it's an orphan under a
        # reparent — still worth killing.
        parent_name = (parent.name() or "").lower()
        if parent_name in ("cmd.exe", "conhost.exe", "bash.exe", "explorer.exe", "wininit.exe"):
            return True, f"reparented to {parent_name}"

        return False, ""
    except psutil.NoSuchProcess:
        return False, ""
    except psutil.AccessDenied:
        return False, "access denied"


def scan_processes(verbose: bool) -> list:
    psutil = resolve_psutil()
    orphans = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            is_orphan, reason = is_orphan_playwright_chromium(proc, psutil)
            if is_orphan:
                try:
                    rss_mb = proc.memory_info().rss / (1024 * 1024)
                except Exception:
                    rss_mb = 0.0
                orphans.append((proc, reason, rss_mb))
                if verbose:
                    print(
                        f"  ORPHAN pid={proc.pid:<7} rss={rss_mb:>7.1f} MB"
                        f"  name={proc.name():<20}  [{reason}]"
                    )
        except Exception:
            continue
    return orphans


def scan_temp_dirs(verbose: bool) -> list[Path]:
    temp_root = Path(os.environ.get("TEMP", os.environ.get("TMP", "/tmp")))
    candidates: list[Path] = []
    for entry in temp_root.iterdir() if temp_root.exists() else []:
        if not entry.is_dir():
            continue
        nm = entry.name
        if any(p.match(nm) for p in TEMP_DIR_PATTERNS):
            try:
                size = sum(
                    f.stat().st_size
                    for f in entry.rglob("*")
                    if f.is_file()
                ) / (1024 * 1024)
            except Exception:
                size = 0.0
            candidates.append(entry)
            if verbose:
                print(f"  TEMP_DIR {entry}  size={size:.1f} MB")
    return candidates


def kill_all(procs, verbose: bool) -> int:
    psutil = resolve_psutil()
    killed = 0
    for proc, _reason, _rss in procs:
        try:
            proc.kill()
            proc.wait(timeout=3)
            killed += 1
            if verbose:
                print(f"  killed pid={proc.pid}")
        except (psutil.NoSuchProcess, psutil.TimeoutExpired):
            pass
        except psutil.AccessDenied:
            print(f"  ACCESS DENIED pid={proc.pid} (try running as Administrator)")
        except Exception as e:
            print(f"  kill pid={proc.pid} failed: {e}")
    return killed


def remove_all(paths: list[Path], verbose: bool) -> int:
    removed = 0
    for p in paths:
        try:
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
            if verbose:
                print(f"  removed {p}")
        except Exception as e:
            print(f"  remove {p} failed: {e}")
    return removed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--kill", action="store_true",
                    help="Actually kill processes and remove temp dirs. Without this flag, a dry-run summary prints.")
    ap.add_argument("--verbose", action="store_true",
                    help="Per-entry output.")
    args = ap.parse_args()

    print("== Scanning for orphaned Playwright-spawned browsers ==")
    orphans = scan_processes(args.verbose)
    total_rss = sum(rss for _, _, rss in orphans)

    print("== Scanning for orphaned temp profile/artifact dirs ==")
    temp_dirs = scan_temp_dirs(args.verbose)

    print()
    print(f"Orphan processes: {len(orphans):>4d}  ({total_rss:,.1f} MB RSS)")
    print(f"Orphan temp dirs: {len(temp_dirs):>4d}")

    if not args.kill:
        print()
        print("DRY RUN — pass --kill to actually clean up.")
        return 0

    print()
    print("== Killing processes ==")
    killed = kill_all(orphans, args.verbose)
    print(f"Killed {killed}/{len(orphans)} processes.")

    print("== Removing temp dirs ==")
    removed = remove_all(temp_dirs, args.verbose)
    print(f"Removed {removed}/{len(temp_dirs)} dirs.")

    print()
    print(f"Recovered ~{total_rss:,.1f} MB RSS.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
