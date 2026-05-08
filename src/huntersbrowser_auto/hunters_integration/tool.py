"""Hunters agent tool — @register_tool compatible browser_auto.

Replaces skyvern_browser as the primary browser automation tool.
The agent calls this tool with an action parameter, and it delegates
to the HuntersBrowser instance stored in the ContextVar.

Zero extra LLM calls — the agent reads the accessibility tree directly.
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any

from hunters.tools.registry import register_tool

logger = logging.getLogger(__name__)


@register_tool(sandbox_execution=False)
async def browser_auto(
    action: str,
    url: str | None = None,
    ref: str | None = None,
    value: str | None = None,
    query: str | None = None,
    expression: str | None = None,
    js_code: str | None = None,
    code: str | None = None,
    script: str | None = None,
    filter: str = "all",
    username: str | None = None,
    password: str | None = None,
    option: str | None = None,
    direction: str = "down",
    full_page: bool = False,
    agent_state: Any = None,
) -> dict[str, Any]:
    """Browser automation via accessibility tree — no vision model needed.

    Actions:
        read_page  — Get the page's accessibility tree with element refs
        find       — Natural language element search (e.g. "login button")
        click      — Click an element by ref
        fill       — Fill an input by ref
        select     — Select a dropdown option by ref
        check      — Check/uncheck a checkbox by ref
        navigate   — Go to a URL
        go_back    — Browser back
        screenshot — Capture page as PNG (evidence only)
        execute_js — Run JavaScript in page context
        get_cookies — Get session cookies
        login      — Auto-login with credentials
        scroll     — Scroll the page
    """
    from huntersbrowser_auto.hunters_integration.context_bridge import (
        get_browser,
        share_cookies_to_hunters,
        get_credentials_for_url,
    )

    browser = get_browser()
    if browser is None:
        return {"error": "Browser not initialized. This is a system error — browser should be created at scan start."}

    # Get the session ID — we use a single session per agent run
    sessions = list(browser._last_snapshots.keys())
    if not sessions:
        # Check backend sessions
        if hasattr(browser._backend, "_sessions"):
            sessions = list(browser._backend._sessions.keys())
    sid = sessions[0] if sessions else None

    if sid is None and action not in ("navigate",):
        return {"error": "No browser session. Call navigate first to open a page."}

    try:
        if action == "read_page":
            snap = await browser.read_page(sid, filter=filter)
            tree_text = snap.format_tree()
            return {
                "success": True,
                "url": snap.url,
                "title": snap.title,
                "tree": tree_text,
                "interactive_count": snap.interactive_count,
                "total_count": snap.total_count,
            }

        elif action == "find":
            if not query:
                return {"error": "query parameter required for find action"}
            snap = browser._last_snapshots.get(sid)
            if not snap:
                snap = await browser.read_page(sid, filter="interactive")
            results = browser.find(query, snap, interactive_only=True)
            return {
                "success": True,
                "results": [
                    {
                        "ref": r.ref,
                        "role": r.role,
                        "name": r.name,
                        "confidence": r.confidence,
                    }
                    for r in results[:10]
                ],
                "count": len(results),
            }

        elif action == "click":
            if not ref:
                return {"error": "ref parameter required for click action"}
            result = await browser.click(sid, ref)
            if result.success:
                # Share any new cookies after click (might trigger login)
                try:
                    cookies = await browser.get_cookies(sid)
                    if cookies:
                        share_cookies_to_hunters(cookies)
                except Exception:
                    pass
            return {
                "success": result.success,
                "error": result.error,
                "url": result.url,
                "title": result.title,
            }

        elif action == "fill":
            if not ref or value is None:
                return {"error": "ref and value parameters required for fill action"}
            result = await browser.fill(sid, ref, value)
            return {
                "success": result.success,
                "error": result.error,
                "url": result.url,
            }

        elif action == "select":
            if not ref or not option:
                return {"error": "ref and option parameters required for select action"}
            result = await browser.select(sid, ref, option)
            return {"success": result.success, "error": result.error}

        elif action == "check":
            if not ref:
                return {"error": "ref parameter required for check action"}
            checked = value != "false" if value else True
            result = await browser.check(sid, ref, checked)
            return {"success": result.success, "error": result.error}

        elif action == "navigate":
            if not url:
                return {"error": "url parameter required for navigate action"}

            if sid is None:
                # Auto-create session on first navigate
                sid = await browser.create_session()

            state = await browser.navigate(sid, url)
            # Share cookies after navigation
            try:
                cookies = await browser.get_cookies(sid)
                if cookies:
                    share_cookies_to_hunters(cookies)
            except Exception:
                pass
            return {
                "success": True,
                "url": state.url,
                "title": state.title,
                "cookies_count": len(state.cookies),
            }

        elif action == "go_back":
            state = await browser.go_back(sid)
            return {"success": True, "url": state.url, "title": state.title}

        elif action == "screenshot":
            screenshot_bytes = await browser.screenshot(sid, full_page=full_page)
            b64 = base64.b64encode(screenshot_bytes).decode("utf-8")
            return {
                "success": True,
                "screenshot": b64,
                "size_bytes": len(screenshot_bytes),
                "format": "png",
            }

        elif action in ("execute_js", "execute_javascript", "eval"):
            # Accept multiple parameter name aliases for JS execution
            expression = expression or js_code or code or script
            if not expression:
                return {"error": "expression parameter required for execute_js action (use 'expression', 'js_code', 'code', or 'script')"}
            result = await browser.execute_js(sid, expression)
            return {
                "success": True,
                "result": str(result) if result is not None else None,
            }

        elif action == "get_cookies":
            cookies = await browser.get_cookies(sid)
            # Also share to Hunters session store
            if cookies:
                share_cookies_to_hunters(cookies)
            return {
                "success": True,
                "cookies": [
                    {"name": c.get("name"), "domain": c.get("domain"), "value": c.get("value", "")[:20] + "..."}
                    for c in cookies[:20]
                ],
                "count": len(cookies),
            }

        elif action == "login":
            if not url:
                return {"error": "url parameter required for login action"}

            # Try to get credentials from Hunters credential store
            login_user = username
            login_pass = password
            if not login_user or not login_pass:
                cred = get_credentials_for_url(url)
                if cred:
                    login_user = login_user or getattr(cred, "username", None)
                    login_pass = login_pass or getattr(cred, "password", None)

            if not login_user or not login_pass:
                return {"error": "username and password required (provide directly or via credential store)"}

            result = await browser.login(sid, url, login_user, login_pass)
            if result.success and result.cookies:
                share_cookies_to_hunters(result.cookies)
            return {
                "success": result.success,
                "error": result.error,
                "url": result.url,
                "cookies_count": len(result.cookies),
                "strategy": result.strategy,
            }

        elif action == "scroll":
            result = await browser.scroll(sid, direction)
            return {"success": result.success, "url": result.url}

        elif action == "hover":
            if not ref:
                return {"error": "ref parameter required for hover action"}
            result = await browser.hover(sid, ref)
            return {"success": result.success, "error": result.error}

        else:
            return {
                "error": f"Unknown action: {action}",
                "available_actions": [
                    "read_page", "find", "click", "fill", "select", "check",
                    "navigate", "go_back", "screenshot", "execute_js",
                    "get_cookies", "login", "scroll", "hover",
                ],
            }

    except Exception as e:
        logger.error(f"browser_auto error (action={action}): {e}", exc_info=True)
        return {"error": str(e), "action": action}
