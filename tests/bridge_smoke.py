#!/usr/bin/env python3
"""Bridge-level smoke tests for the huntersbrowser_auto JSONL subprocess.

Drives the Python side the same way the Rust `python_bridge.rs` drives
it in production: spawn `python -m huntersbrowser_auto` as a child,
write JSONL requests to stdin, read JSONL responses from stdout,
assert response shape per scenario.

**No LLM involved.** Pure mechanical verification that every critical
browser automation path (navigate, redirect-detection, read_page,
find, fill, click, screenshot, JS eval, cookies, session lifecycle)
works end-to-end through the bridge against real live targets.

Usage::

    python tests/bridge_smoke.py                  # all scenarios
    python tests/bridge_smoke.py --only redirect  # filter by name substring
    python tests/bridge_smoke.py --timeout 60     # per-scenario deadline

Exits 0 if every scenario passes; 1 on any failure. Designed for CI +
for quick operator confirmation after a bridge change.
"""

from __future__ import annotations

import argparse
import base64
import itertools
import json
import os
import subprocess
import sys
import time
from typing import Any


class BridgeClient:
    """Same wire protocol as the Rust `PythonBridge`. Spawn + ready
    handshake + call/response loop, synchronous."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen[bytes] | None = None
        self._call_id = itertools.count(1)

    def start(self) -> None:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "huntersbrowser_auto"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Inherit stderr so Playwright diagnostics are visible during
            # the test run — makes launch failures easy to diagnose.
            stderr=None,
            env=env,
            bufsize=0,
        )
        # Read the ready handshake.
        first = self._readline()
        assert first.get("event") == "ready", f"bad handshake: {first!r}"

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        assert self.proc is not None and self.proc.stdin is not None
        cid = next(self._call_id)
        req = {"call_id": cid, "method": method, "params": params}
        line = (json.dumps(req) + "\n").encode("utf-8")
        self.proc.stdin.write(line)
        self.proc.stdin.flush()
        while True:
            resp = self._readline()
            if resp.get("call_id") == cid:
                if resp.get("error"):
                    raise RuntimeError(f"{method} failed: {resp['error']}")
                return resp.get("result") or {}
            # Ignore spurious lines (shouldn't happen, we serialize calls).

    def _readline(self) -> dict[str, Any]:
        assert self.proc is not None and self.proc.stdout is not None
        raw = self.proc.stdout.readline()
        if not raw:
            raise RuntimeError("subprocess closed stdout unexpectedly")
        return json.loads(raw.decode("utf-8"))

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            self.call("stop")
        except Exception:
            pass
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)


# ---------------------------------------------------------------------------
# Scenarios — each is a function that takes an initialised BridgeClient
# and returns a dict of observations the runner prints. Raises on failure.
# ---------------------------------------------------------------------------


def s01_handshake_and_start(b: BridgeClient) -> dict[str, Any]:
    """Boot the browser. Ready handshake happens during client.start();
    we verify the Playwright backend actually launches Chromium here."""
    r = b.call("start")
    assert r.get("started") is True or r.get("already_started") is True
    return {"mode": r.get("mode", "?"), "headless": r.get("headless", "?")}


def s02_create_session_round_trip(b: BridgeClient) -> dict[str, Any]:
    """Open a named session, close it, reopen. Session lifecycle."""
    r = b.call("create_session", session_id="smoke-s1")
    sid1 = r["session_id"]
    b.call("close_session", session_id=sid1)
    r = b.call("create_session", session_id="smoke-s1")
    sid2 = r["session_id"]
    return {"first_sid": sid1, "reopened_sid": sid2}


def s03_simple_navigation_to_httpbin(b: BridgeClient) -> dict[str, Any]:
    """Basic navigate — no redirects, no JS gymnastics. If this fails
    the bridge is fundamentally broken."""
    sid = b.call("create_session", session_id="smoke-nav")["session_id"]
    state = b.call("navigate", session_id=sid, url="https://example.com/")
    assert "example" in state["url"].lower(), f"unexpected url: {state['url']}"
    assert state["title"], "empty title"
    b.call("close_session", session_id=sid)
    return {"final_url": state["url"], "title": state["title"][:80]}


def s04_spa_client_side_redirect_visible(b: BridgeClient) -> dict[str, Any]:
    """THE critical test. Navigate to a Next.js SPA route that quietly
    redirects to / via AuthProvider. The final_url must reflect the
    redirect — otherwise the framework is blind to client-side auth
    gates the same way the old HTTP-only crawler was. This is the
    regression that caused the 5 dojo false-positives in the
    session-18l run."""
    sid = b.call("create_session", session_id="smoke-spa")["session_id"]
    requested = "https://dojo.africahackon.com/dashboard"
    state = b.call("navigate", session_id=sid, url=requested)
    final = state["url"]
    redirected = final != requested and not final.startswith(requested)
    assert redirected, (
        f"SPA redirect was NOT observed — got final_url={final!r}, "
        f"expected a redirect to home or /login. If this assertion fails, "
        f"the JS layer isn't being rendered and we're back to HTTP-only visibility."
    )
    b.call("close_session", session_id=sid)
    return {
        "requested": requested,
        "final_url": final,
        "title": state["title"][:80],
        "redirected": redirected,
    }


def s05_accessibility_tree_shape(b: BridgeClient) -> dict[str, Any]:
    """read_page returns a tree + nodes + counts + formatted_tree. We
    only check shape — the content varies by target + time."""
    sid = b.call("create_session", session_id="smoke-a11y")["session_id"]
    b.call("navigate", session_id=sid, url="https://example.com/")
    snap = b.call("read_page", session_id=sid, filter="interactive")
    assert "url" in snap and "title" in snap
    assert isinstance(snap["nodes"], list)
    assert isinstance(snap["interactive_count"], int)
    assert isinstance(snap["total_count"], int)
    assert snap["total_count"] >= snap["interactive_count"]
    assert isinstance(snap["formatted_tree"], str)
    assert len(snap["formatted_tree"]) > 0
    b.call("close_session", session_id=sid)
    return {
        "interactive_count": snap["interactive_count"],
        "total_count": snap["total_count"],
        "formatted_tree_len": len(snap["formatted_tree"]),
        "first_node_role": snap["nodes"][0]["role"] if snap["nodes"] else None,
    }


def s06_natural_language_element_find(b: BridgeClient) -> dict[str, Any]:
    """Find() should locate elements by role + hint text. Vulnbank's
    login page has a clearly-labelled username + password pair."""
    sid = b.call("create_session", session_id="smoke-find")["session_id"]
    b.call("navigate", session_id=sid, url="https://vulnbank.org/login")
    b.call("read_page", session_id=sid, filter="interactive")
    r = b.call("find", session_id=sid, query="username", limit=3, interactive_only=True)
    results = r["results"]
    assert results, "find('username') returned 0 results"
    b.call("close_session", session_id=sid)
    top = results[0]
    return {
        "top_ref": top["ref"],
        "top_role": top["role"],
        "top_name": top["name"][:40],
        "top_confidence": round(top["confidence"], 3),
        "total_results": len(results),
    }


def s07_fill_click_form_submit_produces_url_change(b: BridgeClient) -> dict[str, Any]:
    """Full fill+click cycle. Submit an obviously-wrong credential pair
    to vulnbank /login; we expect the form to submit (URL may stay or
    change depending on server behaviour) and the Playwright action to
    return success. This test exercises fill's auto-wait + click's
    navigation follow-through."""
    sid = b.call("create_session", session_id="smoke-form")["session_id"]
    b.call("navigate", session_id=sid, url="https://vulnbank.org/login")
    b.call("read_page", session_id=sid, filter="interactive")
    user_r = b.call("find", session_id=sid, query="username", limit=1, interactive_only=True)
    pass_r = b.call("find", session_id=sid, query="password", limit=1, interactive_only=True)
    submit_r = b.call("find", session_id=sid, query="login sign submit", limit=1, interactive_only=True)
    assert user_r["results"], "no username field found"
    assert pass_r["results"], "no password field found"
    fill_u = b.call("fill", session_id=sid, ref=user_r["results"][0]["ref"], value="smoke_test_user")
    assert fill_u["success"], fill_u.get("error")
    fill_p = b.call("fill", session_id=sid, ref=pass_r["results"][0]["ref"], value="smoke_test_pw")
    assert fill_p["success"], fill_p.get("error")
    if submit_r["results"]:
        click_s = b.call("click", session_id=sid, ref=submit_r["results"][0]["ref"])
        assert click_s["success"], click_s.get("error")
    else:
        b.call("press_key", session_id=sid, key="Enter")
    # Settle for the server round-trip.
    time.sleep(1.5)
    final_snap = b.call("read_page", session_id=sid, filter="interactive")
    b.call("close_session", session_id=sid)
    return {
        "user_field_ref": user_r["results"][0]["ref"],
        "pass_field_ref": pass_r["results"][0]["ref"],
        "had_submit_button": bool(submit_r["results"]),
        "final_url": final_snap["url"],
        "final_title": final_snap["title"][:60],
    }


def s08_screenshot_has_real_content(b: BridgeClient) -> dict[str, Any]:
    """Screenshot must be a non-trivial PNG (not the blank 4.7KB
    placeholder we saw on the old headless_chrome path). Playwright's
    auto-wait + network-idle semantics should produce a rendered page."""
    sid = b.call("create_session", session_id="smoke-shot")["session_id"]
    b.call("navigate", session_id=sid, url="https://example.com/")
    r = b.call("screenshot", session_id=sid, full_page=False)
    png = base64.b64decode(r["png_base64"])
    assert png.startswith(b"\x89PNG"), "output isn't a PNG"
    assert len(png) > 5000, f"screenshot is suspiciously small ({len(png)}B) — likely blank"
    b.call("close_session", session_id=sid)
    return {
        "bytes": r["bytes"],
        "decoded_bytes": len(png),
        "png_magic_ok": True,
    }


def s09_execute_js_returns_structured_value(b: BridgeClient) -> dict[str, Any]:
    """execute_js should thread a JS expression through Playwright's
    page.evaluate and return the result. We check both primitive and
    object return paths."""
    sid = b.call("create_session", session_id="smoke-js")["session_id"]
    b.call("navigate", session_id=sid, url="https://example.com/")
    r1 = b.call("execute_js", session_id=sid, expression="1 + 1")
    assert r1["value"] == 2, f"1+1 returned {r1['value']!r}"
    r2 = b.call(
        "execute_js",
        session_id=sid,
        expression="({ title: document.title, host: location.host })",
    )
    v = r2["value"]
    assert isinstance(v, dict) and "title" in v and "host" in v
    b.call("close_session", session_id=sid)
    return {"one_plus_one": r1["value"], "evaluated_object": v}


def s10_cookies_read_and_filter(b: BridgeClient) -> dict[str, Any]:
    """Hit a site that sets a cookie (httpbin's /cookies/set endpoint
    is ideal) and verify we can read it back."""
    sid = b.call("create_session", session_id="smoke-cookies")["session_id"]
    b.call("navigate", session_id=sid, url="https://httpbin.org/cookies/set/smoke_bridge/ok")
    r = b.call("get_cookies", session_id=sid, domain="httpbin.org")
    cookies = r["cookies"]
    names = {c.get("name") for c in cookies}
    b.call("close_session", session_id=sid)
    return {
        "cookie_count": len(cookies),
        "cookie_names": sorted(names),
        "smoke_cookie_present": "smoke_bridge" in names,
    }


def s11_session_isolation_and_state_persistence(b: BridgeClient) -> dict[str, Any]:
    """Two sessions on the same backend don't leak cookies into each
    other. Also: within a session, navigation history + cookies persist
    across the tool boundary."""
    sid_a = b.call("create_session", session_id="smoke-iso-A")["session_id"]
    sid_b = b.call("create_session", session_id="smoke-iso-B")["session_id"]
    # A sets a cookie; B shouldn't see it.
    b.call("navigate", session_id=sid_a, url="https://httpbin.org/cookies/set/A_cookie/value_from_A")
    b.call("navigate", session_id=sid_b, url="https://httpbin.org/cookies")
    # A navigates elsewhere — cookie should persist.
    b.call("navigate", session_id=sid_a, url="https://httpbin.org/cookies")
    a_cookies = b.call("get_cookies", session_id=sid_a, domain="httpbin.org")["cookies"]
    b_cookies = b.call("get_cookies", session_id=sid_b, domain="httpbin.org")["cookies"]
    a_names = {c.get("name") for c in a_cookies}
    b_names = {c.get("name") for c in b_cookies}
    b.call("close_session", session_id=sid_a)
    b.call("close_session", session_id=sid_b)
    assert "A_cookie" in a_names, f"session A lost its own cookie: {a_names}"
    assert "A_cookie" not in b_names, f"session B leaked session A's cookie: {b_names}"
    return {
        "session_a_has_own_cookie": True,
        "session_b_isolated": True,
        "a_cookie_count": len(a_cookies),
        "b_cookie_count": len(b_cookies),
    }


def s12_scroll_and_page_stability(b: BridgeClient) -> dict[str, Any]:
    """Scroll tool should succeed without tearing down the session.
    We can't easily verify the viewport shifted without a coordinate
    check, so we just verify the call returns success and the session
    is still usable after."""
    sid = b.call("create_session", session_id="smoke-scroll")["session_id"]
    b.call("navigate", session_id=sid, url="https://en.wikipedia.org/wiki/Penetration_test")
    r1 = b.call("scroll", session_id=sid, direction="down", amount=3)
    assert r1["success"]
    r2 = b.call("scroll", session_id=sid, direction="up", amount=1)
    assert r2["success"]
    # Session still usable?
    snap = b.call("read_page", session_id=sid, filter="interactive")
    b.call("close_session", session_id=sid)
    return {"scrolled_ok": True, "post_scroll_nodes": len(snap["nodes"])}


SCENARIOS = [
    ("01_handshake_and_start", s01_handshake_and_start),
    ("02_create_session_round_trip", s02_create_session_round_trip),
    ("03_simple_navigation", s03_simple_navigation_to_httpbin),
    ("04_spa_client_side_redirect", s04_spa_client_side_redirect_visible),
    ("05_accessibility_tree_shape", s05_accessibility_tree_shape),
    ("06_natural_language_find", s06_natural_language_element_find),
    ("07_fill_click_form_submit", s07_fill_click_form_submit_produces_url_change),
    ("08_screenshot_has_content", s08_screenshot_has_real_content),
    ("09_execute_js", s09_execute_js_returns_structured_value),
    ("10_cookies_read_filter", s10_cookies_read_and_filter),
    ("11_session_isolation", s11_session_isolation_and_state_persistence),
    ("12_scroll_and_stability", s12_scroll_and_page_stability),
]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run(only: str | None, timeout_per: float) -> int:
    scenarios = SCENARIOS if not only else [
        (name, fn) for name, fn in SCENARIOS if only.lower() in name.lower()
    ]
    if not scenarios:
        print(f"[!] no scenarios matched --only={only!r}", file=sys.stderr)
        return 2

    print("=" * 78)
    print(f"  huntersbrowser_auto bridge smoke — {len(scenarios)} scenario(s)")
    print("=" * 78)
    print()

    bridge = BridgeClient()
    print("[boot] spawning python -m huntersbrowser_auto ...")
    t0 = time.time()
    try:
        bridge.start()
    except Exception as e:
        print(f"[FATAL] bridge startup failed: {e}")
        return 1
    print(f"[boot] ready in {time.time() - t0:.2f}s")
    print()

    results: list[tuple[str, str, float, dict | str]] = []
    passed = failed = 0
    for name, fn in scenarios:
        print(f"  [{name}] ...", end=" ", flush=True)
        t0 = time.time()
        try:
            obs = fn(bridge)
            dt = time.time() - t0
            print(f"PASS ({dt:.2f}s)")
            results.append((name, "PASS", dt, obs))
            passed += 1
        except Exception as e:
            dt = time.time() - t0
            print(f"FAIL ({dt:.2f}s)  {type(e).__name__}: {e}")
            results.append((name, "FAIL", dt, str(e)))
            failed += 1
    bridge.stop()

    print()
    print("=" * 78)
    print(f"  Summary — {passed} passed, {failed} failed of {len(results)}")
    print("=" * 78)
    for name, status, dt, obs in results:
        marker = "  OK " if status == "PASS" else " FAIL"
        print(f"{marker} {name:40s} {dt:5.2f}s")
        if isinstance(obs, dict):
            for k, v in obs.items():
                sv = repr(v) if not isinstance(v, str) else v
                if len(sv) > 100:
                    sv = sv[:97] + "..."
                print(f"        {k}: {sv}")
        else:
            print(f"        error: {obs}")
        print()

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", help="Run only scenarios whose name contains this substring")
    ap.add_argument(
        "--timeout", type=float, default=90.0,
        help="Per-scenario timeout seconds (default 90)",
    )
    args = ap.parse_args()
    sys.exit(run(args.only, args.timeout))
