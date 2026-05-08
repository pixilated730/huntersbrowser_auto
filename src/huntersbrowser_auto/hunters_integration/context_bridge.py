"""Bridge between Hunters ContextVars and HuntersBrowser.

Reads scope rules, credentials, and session cookies from Hunters'
context system and wires them into the HuntersBrowser instance.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any

logger = logging.getLogger(__name__)

# ContextVar holding the HuntersBrowser instance for the current agent run
_browser_instance: ContextVar["Any | None"] = ContextVar(
    "hunters_browser_instance", default=None
)


def set_browser(browser: Any) -> None:
    _browser_instance.set(browser)


def get_browser() -> Any | None:
    return _browser_instance.get()


def clear_browser() -> None:
    _browser_instance.set(None)


async def create_browser_for_scan(
    scan_config: dict[str, Any] | None = None,
    *,
    mode: str = "headless",
    headless: bool = True,
) -> tuple[Any, str]:
    """Create and configure a HuntersBrowser for a scan.

    Returns (browser_instance, session_id).
    """
    from huntersbrowser_auto import HuntersBrowser

    # Build scope rules from Hunters ScopeEnforcer if available
    scope_rules: list[dict] = []
    try:
        from hunters.tools.context import get_scope_enforcer
        enforcer = get_scope_enforcer()
        if enforcer and hasattr(enforcer, "_rules"):
            for rule in enforcer._rules:
                scope_rules.append({
                    "action": rule.action.value if hasattr(rule.action, "value") else str(rule.action),
                    "type": rule.rule_type.value if hasattr(rule.rule_type, "value") else "url",
                    "value": rule.value,
                })
    except Exception as e:
        logger.debug(f"Could not load scope rules: {e}")

    browser = HuntersBrowser(
        mode=mode,
        headless=headless,
        scope_rules=scope_rules,
    )
    await browser.start()

    # Inject existing cookies if any
    cookies: list[dict] = []
    try:
        from hunters.tools.context import get_session_cookies
        cookies = get_session_cookies()
    except Exception:
        pass

    sid = await browser.create_session(cookies=cookies if cookies else None)

    set_browser(browser)
    logger.info(f"HuntersBrowser created (mode={mode}, session={sid})")
    return browser, sid


async def cleanup_browser() -> None:
    """Stop and clean up the browser instance."""
    browser = get_browser()
    if browser:
        try:
            await browser.stop()
        except Exception as e:
            logger.debug(f"Browser cleanup error: {e}")
        clear_browser()
    logger.info("HuntersBrowser cleaned up")


def share_cookies_to_hunters(cookies: list[dict]) -> None:
    """Push browser cookies into Hunters' shared session store."""
    try:
        from hunters.tools.context import set_session_cookies
        set_session_cookies(cookies)
        logger.debug(f"Shared {len(cookies)} cookies to Hunters session store")
    except Exception as e:
        logger.debug(f"Could not share cookies: {e}")


def get_credentials_for_url(url: str) -> dict | None:
    """Get Hunters credentials matching a URL."""
    try:
        from hunters.tools.context import get_credentials_for_url as _get_creds
        return _get_creds(url)
    except Exception:
        return None
