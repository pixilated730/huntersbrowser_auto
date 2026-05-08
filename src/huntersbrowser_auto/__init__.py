"""huntersbrowser_auto — Accessibility-tree browser automation for pentesting.

Two modes:
  - headless: Playwright backend for Docker / CI / automated scans
  - extension: Chrome extension backend for controlling real browsers

Usage:
    from huntersbrowser_auto import HuntersBrowser

    browser = HuntersBrowser(mode="headless")
    await browser.start()
    sid = await browser.create_session()

    await browser.navigate(sid, "https://target.com/login")
    snap = await browser.read_page(sid, filter="interactive")
    print(snap.format_tree())

    results = await browser.find(sid, "username input")
    await browser.fill(sid, results[0].ref, "admin")
    await browser.click(sid, "ref_5")

    await browser.stop()
"""

from __future__ import annotations

import logging
from typing import Any

from huntersbrowser_auto.core.types import (
    AccessibilityNode,
    ActionResult,
    CapturedRequest,
    Evidence,
    FindResult,
    LoginResult,
    PageSnapshot,
    PageState,
)
from huntersbrowser_auto.core.element_finder import ElementFinder
from huntersbrowser_auto.core.protocol import BrowserBackend

logger = logging.getLogger(__name__)

__version__ = "0.1.0"


class HuntersBrowser:
    """Unified facade for browser automation.

    Wraps either PlaywrightBackend (headless) or ExtensionBackend (real browser).
    The caller doesn't need to know which is active — same API either way.
    """

    def __init__(
        self,
        mode: str = "headless",
        *,
        headless: bool = True,
        viewport: tuple[int, int] = (1280, 720),
        user_agent: str | None = None,
        ws_url: str = "ws://localhost:8696",
        scope_rules: list[dict] | None = None,
        **kwargs: Any,
    ):
        self.mode = mode
        self._backend: BrowserBackend
        self.finder = ElementFinder()
        self._scope_rules = scope_rules or []
        self._last_snapshots: dict[str, PageSnapshot] = {}

        if mode == "headless":
            from huntersbrowser_auto.backends.playwright_backend import PlaywrightBackend

            bk_kwargs: dict[str, Any] = {
                "headless": headless,
                "default_viewport": viewport,
            }
            if user_agent:
                bk_kwargs["user_agent"] = user_agent
            bk_kwargs.update(kwargs)
            self._backend = PlaywrightBackend(**bk_kwargs)

        elif mode == "extension":
            from huntersbrowser_auto.backends.extension_backend import ExtensionBackend

            self._backend = ExtensionBackend(**kwargs)

        else:
            raise ValueError(f"Unknown mode: {mode!r}. Use 'headless' or 'extension'.")

    # -- Lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        await self._backend.start()

    async def stop(self) -> None:
        await self._backend.stop()
        self._last_snapshots.clear()

    async def __aenter__(self) -> HuntersBrowser:
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.stop()

    # -- Session management --------------------------------------------------

    async def create_session(
        self,
        session_id: str | None = None,
        *,
        cookies: list[dict] | None = None,
        proxy: str | None = None,
        user_agent: str | None = None,
        viewport: tuple[int, int] | None = None,
    ) -> str:
        return await self._backend.create_session(
            session_id,
            cookies=cookies,
            proxy=proxy,
            user_agent=user_agent,
            viewport=viewport,
        )

    async def close_session(self, session_id: str) -> None:
        await self._backend.close_session(session_id)
        self._last_snapshots.pop(session_id, None)

    # -- Navigation ----------------------------------------------------------

    async def navigate(self, session_id: str, url: str) -> PageState:
        return await self._backend.navigate(session_id, url)

    async def go_back(self, session_id: str) -> PageState:
        return await self._backend.go_back(session_id)

    async def go_forward(self, session_id: str) -> PageState:
        return await self._backend.go_forward(session_id)

    async def reload(self, session_id: str) -> PageState:
        return await self._backend.reload(session_id)

    # -- Accessibility tree --------------------------------------------------

    async def read_page(
        self,
        session_id: str,
        *,
        filter: str = "all",
        max_depth: int = 15,
    ) -> PageSnapshot:
        snap = await self._backend.snapshot(
            session_id, filter=filter, max_depth=max_depth
        )
        self._last_snapshots[session_id] = snap
        return snap

    # -- Element search ------------------------------------------------------

    def find(
        self,
        query: str,
        snapshot: PageSnapshot | None = None,
        session_id: str | None = None,
        *,
        limit: int = 5,
        interactive_only: bool = False,
    ) -> list[FindResult]:
        """Find elements by natural language query.

        Pass either a snapshot directly, or a session_id to use the last
        snapshot from read_page().
        """
        if snapshot is None:
            if session_id is None:
                raise ValueError("Provide either snapshot or session_id")
            snapshot = self._last_snapshots.get(session_id)
            if snapshot is None:
                raise ValueError(
                    f"No snapshot for session {session_id}. Call read_page() first."
                )

        return self.finder.find(
            query, snapshot, limit=limit, interactive_only=interactive_only
        )

    # -- Interaction ---------------------------------------------------------

    async def click(self, session_id: str, ref: str) -> ActionResult:
        return await self._backend.click(session_id, ref)

    async def double_click(self, session_id: str, ref: str) -> ActionResult:
        return await self._backend.double_click(session_id, ref)

    async def fill(self, session_id: str, ref: str, value: str) -> ActionResult:
        return await self._backend.fill(session_id, ref, value)

    async def select(self, session_id: str, ref: str, option: str) -> ActionResult:
        return await self._backend.select(session_id, ref, option)

    async def check(
        self, session_id: str, ref: str, checked: bool = True
    ) -> ActionResult:
        return await self._backend.check(session_id, ref, checked)

    async def hover(self, session_id: str, ref: str) -> ActionResult:
        return await self._backend.hover(session_id, ref)

    async def type_text(self, session_id: str, text: str) -> ActionResult:
        return await self._backend.type_text(session_id, text)

    async def press_key(self, session_id: str, key: str) -> ActionResult:
        return await self._backend.press_key(session_id, key)

    async def scroll(
        self, session_id: str, direction: str = "down", amount: int = 3
    ) -> ActionResult:
        return await self._backend.scroll(session_id, direction, amount)

    # -- Capture & evaluation ------------------------------------------------

    async def screenshot(
        self, session_id: str, *, full_page: bool = False
    ) -> bytes:
        return await self._backend.screenshot(session_id, full_page=full_page)

    async def execute_js(self, session_id: str, expression: str) -> Any:
        return await self._backend.execute_js(session_id, expression)

    # -- Cookies -------------------------------------------------------------

    async def get_cookies(
        self, session_id: str, domain: str | None = None
    ) -> list[dict]:
        return await self._backend.get_cookies(session_id, domain)

    async def set_cookies(self, session_id: str, cookies: list[dict]) -> None:
        await self._backend.set_cookies(session_id, cookies)

    async def clear_cookies(self, session_id: str) -> None:
        await self._backend.clear_cookies(session_id)

    # -- Convenience: auto-login ---------------------------------------------

    async def login(
        self,
        session_id: str,
        url: str,
        username: str,
        password: str,
        *,
        username_hint: str = "username email login",
        password_hint: str = "password",
        submit_hint: str = "login sign submit log",
    ) -> LoginResult:
        """Auto-login using accessibility tree element search.

        Navigates to URL, finds username/password fields and submit button
        via fuzzy matching, fills them, and clicks submit.
        """
        try:
            await self.navigate(session_id, url)
            snap = await self.read_page(session_id, filter="interactive")

            # Find fields
            user_results = self.find(username_hint, snap, interactive_only=True)
            pass_results = self.find(password_hint, snap, interactive_only=True)

            user_fields = [r for r in user_results if r.role in ("textbox", "searchbox")]
            pass_fields = [r for r in pass_results if r.role in ("textbox", "searchbox")]

            if not user_fields:
                return LoginResult(success=False, error="Could not find username field")
            if not pass_fields:
                return LoginResult(success=False, error="Could not find password field")

            # Fill credentials
            await self.fill(session_id, user_fields[0].ref, username)
            await self.fill(session_id, pass_fields[0].ref, password)

            # Find and click submit
            submit_results = self.find(submit_hint, snap, interactive_only=True)
            submit_buttons = [r for r in submit_results if r.role == "button"]

            if submit_buttons:
                await self.click(session_id, submit_buttons[0].ref)
            else:
                # Fallback: press Enter
                await self.press_key(session_id, "Enter")

            cookies = await self.get_cookies(session_id)
            current_url = await self._backend.current_url(session_id)

            return LoginResult(
                success=True,
                url=current_url,
                cookies=cookies,
                strategy="accessibility_tree_autofill",
            )

        except Exception as e:
            logger.error("Auto-login failed: %s", e)
            return LoginResult(success=False, error=str(e))


__all__ = [
    "HuntersBrowser",
    "AccessibilityNode",
    "ActionResult",
    "CapturedRequest",
    "ElementFinder",
    "Evidence",
    "FindResult",
    "LoginResult",
    "PageSnapshot",
    "PageState",
]
