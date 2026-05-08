"""CLI adapter — stdin/stdout JSONL bridge for the Hunters_Sec Rust engine.

The Rust `hunters-browser` crate spawns this module as a long-lived
subprocess and drives it by writing one JSONL request per line to stdin.
We keep a single `HuntersBrowser` instance alive for the lifetime of the
process so cookies, tabs, and JS state survive across calls.

Protocol
========

On startup, we emit one line:

    {"event":"ready","version":"0.1.0","backend":"playwright"}

Then it's a request/response loop. Each stdin line is one request::

    {"call_id": <int>, "method": "<name>", "params": {...}}

Each stdout line is one response matched by `call_id`::

    {"call_id": <int>, "result": {...}, "error": null}

or::

    {"call_id": <int>, "result": null,  "error": "<message>"}

Unknown methods, malformed params, and raised exceptions all come back
as `{"error": "..."}` instead of crashing the subprocess. Shutdown is
by closing stdin (the loop exits, we call `browser.stop()` in finally).

Diagnostic prints go to stderr (never stdout — that'd corrupt the
JSONL stream).

Methods supported (phase 1 — the five Rust tools wired through this
bridge first; more added as we expand)::

    start()                              -> {}
    create_session(session_id?, viewport?, user_agent?, proxy?)
                                         -> {"session_id": "..."}
    navigate(session_id, url, wait_until?)
                                         -> {"url": "...", "title": "...", "cookies": [...]}
    read_page(session_id, filter?, max_depth?)
                                         -> {"url", "title", "tree": AXNode, "nodes": [...],
                                             "interactive_count", "total_count",
                                             "formatted_tree": str}
    click(session_id, ref)               -> ActionResult
    fill(session_id, ref, value)         -> ActionResult
    screenshot(session_id, full_page?)   -> {"png_base64": str, "bytes": int}
    close_session(session_id)            -> {}
    stop()                               -> {}
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import traceback
from typing import Any

from huntersbrowser_auto import HuntersBrowser, __version__


# ---------------------------------------------------------------------------
# I/O helpers
# ---------------------------------------------------------------------------

def _write_line(obj: dict[str, Any]) -> None:
    """Emit one JSON line on stdout. Flushed immediately — the Rust
    reader is waiting on newline, so buffering would deadlock us."""
    sys.stdout.write(json.dumps(obj, separators=(",", ":"), default=str))
    sys.stdout.write("\n")
    sys.stdout.flush()


def _stderr(msg: str) -> None:
    """Diagnostic channel. Never touch stdout here."""
    sys.stderr.write(f"[huntersbrowser_auto] {msg}\n")
    sys.stderr.flush()


async def _read_line(loop: asyncio.AbstractEventLoop) -> str | None:
    """Read one line from stdin without blocking the event loop.
    Returns None on EOF."""
    line = await loop.run_in_executor(None, sys.stdin.readline)
    if not line:
        return None
    return line.rstrip("\r\n")


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

class _State:
    """Mutable per-process state — the browser + the active session IDs.
    The Rust side is expected to manage session lifecycles; we just keep
    them alive until close_session / stop."""

    def __init__(self) -> None:
        self.browser: HuntersBrowser | None = None


async def _method_start(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    """Lazy-init the headless browser. Idempotent — repeat calls are a no-op."""
    if state.browser is not None:
        return {"already_started": True}
    mode = params.get("mode", "headless")
    headless = bool(params.get("headless", True))
    viewport = tuple(params.get("viewport", (1280, 720)))
    state.browser = HuntersBrowser(mode=mode, headless=headless, viewport=viewport)
    await state.browser.start()
    return {"started": True, "mode": mode, "headless": headless}


def _require_browser(state: _State) -> HuntersBrowser:
    if state.browser is None:
        raise RuntimeError("browser not started — call `start` first")
    return state.browser


async def _method_create_session(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    sid = await browser.create_session(
        session_id=params.get("session_id"),
        cookies=params.get("cookies"),
        proxy=params.get("proxy"),
        user_agent=params.get("user_agent"),
        viewport=tuple(params["viewport"]) if params.get("viewport") else None,
    )
    return {"session_id": sid}


async def _method_close_session(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    sid = params["session_id"]
    await browser.close_session(sid)
    return {"closed": sid}


async def _method_navigate(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    sid = params["session_id"]
    url = params["url"]
    # wait_until is informational for now — Playwright handles waiting
    # via its own auto-wait semantics; we expose it so the Rust side
    # can forward the model's hint even if it's currently a no-op.
    state_after = await browser.navigate(sid, url)
    return {
        "url": state_after.url,
        "title": state_after.title,
        "cookies": state_after.cookies,
    }


async def _method_read_page(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    sid = params["session_id"]
    filt = params.get("filter", "all")
    max_depth = int(params.get("max_depth", 15))
    snap = await browser.read_page(sid, filter=filt, max_depth=max_depth)
    return {
        "url": snap.url,
        "title": snap.title,
        "tree": snap.tree.model_dump() if snap.tree else None,
        "nodes": [n.model_dump() for n in snap.nodes],
        "interactive_count": snap.interactive_count,
        "total_count": snap.total_count,
        "formatted_tree": snap.format_tree(max_chars=50_000),
    }


async def _method_find(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    """Natural-language element search against the most recent read_page
    snapshot for this session. Returns up to `limit` candidates sorted by
    confidence. `find` is a pure Python method on the facade — no browser
    round-trip — so it's effectively free."""
    browser = _require_browser(state)
    sid = params["session_id"]
    query = params["query"]
    limit = int(params.get("limit", 5))
    interactive_only = bool(params.get("interactive_only", False))
    results = browser.find(
        query, session_id=sid, limit=limit, interactive_only=interactive_only
    )
    return {
        "results": [
            {
                "ref": r.ref,
                "role": r.role,
                "name": r.name,
                "confidence": r.confidence,
                "match_reasons": r.match_reasons,
            }
            for r in results
        ]
    }


async def _method_click(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    result = await browser.click(params["session_id"], params["ref"])
    return {
        "success": result.success,
        "error": result.error,
        "url": result.url,
        "title": result.title,
    }


async def _method_fill(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    result = await browser.fill(
        params["session_id"], params["ref"], params["value"]
    )
    return {
        "success": result.success,
        "error": result.error,
        "url": result.url,
        "title": result.title,
    }


async def _method_press_key(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    result = await browser.press_key(params["session_id"], params["key"])
    return {
        "success": result.success,
        "error": result.error,
        "url": result.url,
        "title": result.title,
    }


async def _method_scroll(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    result = await browser.scroll(
        params["session_id"],
        direction=params.get("direction", "down"),
        amount=int(params.get("amount", 3)),
    )
    return {
        "success": result.success,
        "error": result.error,
        "url": result.url,
        "title": result.title,
    }


async def _method_execute_js(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    value = await browser.execute_js(params["session_id"], params["expression"])
    return {"value": value}


async def _method_screenshot(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    png_bytes = await browser.screenshot(
        params["session_id"], full_page=bool(params.get("full_page", False))
    )
    return {
        "png_base64": base64.b64encode(png_bytes).decode("ascii"),
        "bytes": len(png_bytes),
    }


async def _method_get_cookies(state: _State, params: dict[str, Any]) -> dict[str, Any]:
    browser = _require_browser(state)
    cookies = await browser.get_cookies(
        params["session_id"], domain=params.get("domain")
    )
    return {"cookies": cookies}


async def _method_stop(state: _State, _params: dict[str, Any]) -> dict[str, Any]:
    if state.browser is not None:
        await state.browser.stop()
        state.browser = None
    return {"stopped": True}


DISPATCH: dict[str, Any] = {
    "start": _method_start,
    "create_session": _method_create_session,
    "close_session": _method_close_session,
    "navigate": _method_navigate,
    "read_page": _method_read_page,
    "find": _method_find,
    "click": _method_click,
    "fill": _method_fill,
    "press_key": _method_press_key,
    "scroll": _method_scroll,
    "execute_js": _method_execute_js,
    "screenshot": _method_screenshot,
    "get_cookies": _method_get_cookies,
    "stop": _method_stop,
}


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

async def _handle_one(state: _State, raw: str) -> None:
    """Parse one stdin line, dispatch, write one stdout response.
    Never raises — all errors become `{"error": "..."}` responses."""
    call_id: int | None = None
    try:
        req = json.loads(raw)
        call_id = req.get("call_id")
        method = req.get("method")
        params = req.get("params") or {}
        if not isinstance(method, str):
            raise ValueError(f"missing or non-string `method`: {method!r}")
        handler = DISPATCH.get(method)
        if handler is None:
            raise ValueError(f"unknown method: {method!r}")
        result = await handler(state, params)
        _write_line({"call_id": call_id, "result": result, "error": None})
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        _stderr(f"call_id={call_id} method=? error={msg}\n{traceback.format_exc()}")
        _write_line({"call_id": call_id, "result": None, "error": msg})


async def _main() -> int:
    state = _State()
    loop = asyncio.get_event_loop()

    _write_line({
        "event": "ready",
        "version": __version__,
        "backend": "playwright",
    })

    try:
        while True:
            line = await _read_line(loop)
            if line is None:
                # EOF — Rust side closed stdin, we should shut down.
                break
            line = line.strip()
            if not line:
                continue
            await _handle_one(state, line)
    finally:
        # Best-effort cleanup. Never raise here — we're on the way out.
        if state.browser is not None:
            try:
                await state.browser.stop()
            except Exception as exc:
                _stderr(f"cleanup stop() failed: {exc}")
    return 0


def main() -> None:
    try:
        code = asyncio.run(_main())
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
