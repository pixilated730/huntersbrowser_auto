"""Playwright-based headless browser backend.

Uses page.accessibility.snapshot() to extract the accessibility tree,
assigns ref IDs, and maps them back to Playwright locators for interaction.
No vision model needed — the tree IS the structured page representation.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    Playwright,
    async_playwright,
)

from huntersbrowser_auto.core.types import (
    INTERACTIVE_ROLES,
    AccessibilityNode,
    ActionResult,
    PageSnapshot,
    PageState,
)

logger = logging.getLogger(__name__)

# Default Chromium launch args (match Kali sandbox pattern)
_DEFAULT_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-web-security",
    "--disable-features=VizDisplayCompositor",
    "--disable-blink-features=AutomationControlled",
]

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_SETTLE_TIMEOUT_MS = 2000
_SETTLE_EXTRA_MS = 200


class PlaywrightBackend:
    """Headless Chromium backend using Playwright's accessibility tree."""

    def __init__(
        self,
        *,
        headless: bool = True,
        default_viewport: tuple[int, int] = (1280, 720),
        user_agent: str = _DEFAULT_USER_AGENT,
        extra_args: list[str] | None = None,
    ):
        self._headless = headless
        self._default_viewport = default_viewport
        self._user_agent = user_agent
        self._extra_args = extra_args or []

        self._pw: Playwright | None = None
        self._browser: Browser | None = None

        # session_id → (BrowserContext, Page)
        self._sessions: dict[str, tuple[BrowserContext, Page]] = {}

        # session_id → {ref_id: Locator}
        self._ref_locators: dict[str, dict[str, Locator]] = {}

        # Monotonic ref counter per session
        self._ref_counters: dict[str, int] = {}

    # -- Lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            headless=self._headless,
            args=_DEFAULT_ARGS + self._extra_args,
        )
        logger.info("PlaywrightBackend started (headless=%s)", self._headless)

    async def stop(self) -> None:
        for sid in list(self._sessions):
            await self.close_session(sid)
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._pw:
            await self._pw.stop()
            self._pw = None
        logger.info("PlaywrightBackend stopped")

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
        if not self._browser:
            raise RuntimeError("Backend not started. Call start() first.")

        sid = session_id or f"session_{uuid.uuid4().hex[:8]}"
        vp = viewport or self._default_viewport
        ua = user_agent or self._user_agent

        context_kwargs: dict[str, Any] = {
            "viewport": {"width": vp[0], "height": vp[1]},
            "user_agent": ua,
            "ignore_https_errors": True,
        }
        if proxy:
            context_kwargs["proxy"] = {"server": proxy}

        ctx = await self._browser.new_context(**context_kwargs)

        if cookies:
            await ctx.add_cookies(cookies)

        page = await ctx.new_page()
        self._sessions[sid] = (ctx, page)
        self._ref_locators[sid] = {}
        self._ref_counters[sid] = 0

        logger.info("Session %s created", sid)
        return sid

    async def close_session(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session:
            ctx, _ = session
            await ctx.close()
        self._ref_locators.pop(session_id, None)
        self._ref_counters.pop(session_id, None)
        logger.info("Session %s closed", session_id)

    # -- Navigation ----------------------------------------------------------

    async def navigate(self, session_id: str, url: str) -> PageState:
        page = self._get_page(session_id)
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        await self._settle(page)
        return await self._page_state(session_id)

    async def go_back(self, session_id: str) -> PageState:
        page = self._get_page(session_id)
        await page.go_back(wait_until="domcontentloaded", timeout=15_000)
        await self._settle(page)
        return await self._page_state(session_id)

    async def go_forward(self, session_id: str) -> PageState:
        page = self._get_page(session_id)
        await page.go_forward(wait_until="domcontentloaded", timeout=15_000)
        await self._settle(page)
        return await self._page_state(session_id)

    async def reload(self, session_id: str) -> PageState:
        page = self._get_page(session_id)
        await page.reload(wait_until="domcontentloaded", timeout=15_000)
        await self._settle(page)
        return await self._page_state(session_id)

    async def current_url(self, session_id: str) -> str:
        return self._get_page(session_id).url

    # -- Accessibility tree --------------------------------------------------

    async def snapshot(
        self,
        session_id: str,
        *,
        filter: str = "all",
        max_depth: int = 15,
    ) -> PageSnapshot:
        page = self._get_page(session_id)
        ctx, _ = self._get_session(session_id)

        # Use CDP (Chrome DevTools Protocol) for accessibility tree
        cdp = await ctx.new_cdp_session(page)
        try:
            result = await cdp.send("Accessibility.getFullAXTree")
        finally:
            await cdp.detach()

        cdp_nodes = result.get("nodes", [])
        if not cdp_nodes:
            return PageSnapshot(
                url=page.url,
                title=await page.title(),
                tree=AccessibilityNode(ref="", role="WebArea", name="(empty)"),
            )

        # Reset ref counter for this snapshot
        self._ref_counters[session_id] = 0
        self._ref_locators[session_id] = {}

        interactive_only = filter == "interactive"

        # Build tree from flat CDP node list
        tree = self._build_tree_from_cdp(
            cdp_nodes, session_id, page, max_depth, interactive_only,
        )

        # Flatten to list
        flat_nodes: list[AccessibilityNode] = []
        self._flatten(tree, flat_nodes)

        interactive_count = sum(1 for n in flat_nodes if n.is_interactive)

        return PageSnapshot(
            url=page.url,
            title=await page.title(),
            nodes=flat_nodes,
            tree=tree,
            interactive_count=interactive_count,
            total_count=len(flat_nodes),
        )

    def _build_tree_from_cdp(
        self,
        cdp_nodes: list[dict[str, Any]],
        session_id: str,
        page: Page,
        max_depth: int,
        interactive_only: bool,
    ) -> AccessibilityNode:
        """Build accessibility tree from CDP flat node list."""
        # CDP returns nodes with nodeId and childIds for parent→child refs
        node_map: dict[str, dict] = {}
        for n in cdp_nodes:
            node_map[n["nodeId"]] = n

        role_count: dict[str, int] = {}

        def build(node_id: str, depth: int) -> AccessibilityNode | None:
            if depth > max_depth:
                return None
            cdp_node = node_map.get(node_id)
            if not cdp_node:
                return None

            role = cdp_node.get("role", {}).get("value", "none")
            name = cdp_node.get("name", {}).get("value", "")

            # Skip ignored/none nodes without useful info
            ignored = cdp_node.get("ignored", False)

            # Extract properties
            props = {}
            for prop in cdp_node.get("properties", []):
                props[prop["name"]] = prop.get("value", {}).get("value")

            # Assign ref ID and build locator
            self._ref_counters[session_id] += 1
            ref_id = f"ref_{self._ref_counters[session_id]}"

            locator = self._build_locator(page, role, name, role_count)
            self._ref_locators[session_id][ref_id] = locator

            node = AccessibilityNode(
                ref=ref_id,
                role=role,
                name=name,
                value=cdp_node.get("value", {}).get("value") if "value" in cdp_node else None,
                description=cdp_node.get("description", {}).get("value") if "description" in cdp_node else None,
                focused=props.get("focused", False),
                checked=props.get("checked"),
                selected=props.get("selected"),
                expanded=props.get("expanded"),
                required=props.get("required"),
                disabled=props.get("disabled"),
                level=props.get("level"),
                depth=depth,
            )

            # Process children
            for child_id in cdp_node.get("childIds", []):
                child = build(child_id, depth + 1)
                if child is None:
                    continue
                # In interactive_only mode, skip non-interactive leaves
                if interactive_only and not child.is_interactive and not child.children:
                    continue
                # Skip 'none' and 'generic' nodes without names (noise)
                if child.role in ("none", "generic", "StaticText") and not child.name and not child.children:
                    continue
                node.children.append(child)

            # If this node was ignored and has no useful children, skip it
            if ignored and not node.children and not node.is_interactive:
                return None

            return node

        # Root is first node
        root_id = cdp_nodes[0]["nodeId"]
        root = build(root_id, 0)

        return root or AccessibilityNode(ref="", role="WebArea", name="(empty)")

    def _build_locator(
        self,
        page: Page,
        role: str,
        name: str,
        role_count: dict[str, int],
    ) -> Locator:
        """Build a Playwright locator from role + name, handling duplicates."""
        key = f"{role}::{name}"
        idx = role_count.get(key, 0)
        role_count[key] = idx + 1

        # Map accessibility roles to Playwright's AriaRole values
        aria_role = _ROLE_MAP.get(role, role)

        try:
            if name:
                loc = page.get_by_role(aria_role, name=name)  # type: ignore[arg-type]
            else:
                loc = page.get_by_role(aria_role)  # type: ignore[arg-type]

            if idx > 0:
                loc = loc.nth(idx)
            return loc
        except Exception:
            # Fallback: use the generic locator
            return page.locator(f'[role="{role}"]').nth(idx)

    @staticmethod
    def _flatten(node: AccessibilityNode, result: list[AccessibilityNode]) -> None:
        result.append(node)
        for child in node.children:
            PlaywrightBackend._flatten(child, result)

    # -- Interaction ---------------------------------------------------------

    async def click(self, session_id: str, ref: str) -> ActionResult:
        return await self._act(session_id, ref, "click")

    async def double_click(self, session_id: str, ref: str) -> ActionResult:
        return await self._act(session_id, ref, "dblclick")

    async def fill(self, session_id: str, ref: str, value: str) -> ActionResult:
        locator = self._get_locator(session_id, ref)
        if locator is None:
            return ActionResult(success=False, error=f"Unknown ref: {ref}. Call read_page() first.")
        try:
            await locator.fill(value, timeout=5000)
            page = self._get_page(session_id)
            await self._settle(page)
            return ActionResult(
                success=True,
                url=page.url,
                title=await page.title(),
            )
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def select(self, session_id: str, ref: str, option: str) -> ActionResult:
        locator = self._get_locator(session_id, ref)
        if locator is None:
            return ActionResult(success=False, error=f"Unknown ref: {ref}")
        try:
            await locator.select_option(label=option, timeout=5000)
            page = self._get_page(session_id)
            await self._settle(page)
            return ActionResult(success=True, url=page.url, title=await page.title())
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def check(
        self, session_id: str, ref: str, checked: bool = True
    ) -> ActionResult:
        locator = self._get_locator(session_id, ref)
        if locator is None:
            return ActionResult(success=False, error=f"Unknown ref: {ref}")
        try:
            if checked:
                await locator.check(timeout=5000)
            else:
                await locator.uncheck(timeout=5000)
            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def hover(self, session_id: str, ref: str) -> ActionResult:
        return await self._act(session_id, ref, "hover")

    async def type_text(self, session_id: str, text: str) -> ActionResult:
        page = self._get_page(session_id)
        try:
            await page.keyboard.type(text)
            return ActionResult(success=True, url=page.url, title=await page.title())
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def press_key(self, session_id: str, key: str) -> ActionResult:
        page = self._get_page(session_id)
        try:
            await page.keyboard.press(key)
            await self._settle(page)
            return ActionResult(success=True, url=page.url, title=await page.title())
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def scroll(
        self, session_id: str, direction: str = "down", amount: int = 3
    ) -> ActionResult:
        page = self._get_page(session_id)
        delta = amount * 100
        try:
            if direction == "down":
                await page.mouse.wheel(0, delta)
            elif direction == "up":
                await page.mouse.wheel(0, -delta)
            elif direction == "right":
                await page.mouse.wheel(delta, 0)
            elif direction == "left":
                await page.mouse.wheel(-delta, 0)
            return ActionResult(success=True, url=page.url, title=await page.title())
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    # -- Capture & evaluation ------------------------------------------------

    async def screenshot(
        self, session_id: str, *, full_page: bool = False
    ) -> bytes:
        page = self._get_page(session_id)
        return await page.screenshot(full_page=full_page, type="png")

    async def execute_js(self, session_id: str, expression: str) -> Any:
        page = self._get_page(session_id)
        return await page.evaluate(expression)

    # -- Cookies -------------------------------------------------------------

    async def get_cookies(
        self, session_id: str, domain: str | None = None
    ) -> list[dict]:
        ctx, _ = self._get_session(session_id)
        cookies = await ctx.cookies()
        if domain:
            cookies = [
                c for c in cookies
                if domain in c.get("domain", "")
            ]
        return cookies

    async def set_cookies(self, session_id: str, cookies: list[dict]) -> None:
        ctx, _ = self._get_session(session_id)
        await ctx.add_cookies(cookies)

    async def clear_cookies(self, session_id: str) -> None:
        ctx, _ = self._get_session(session_id)
        await ctx.clear_cookies()

    # -- Internal helpers ----------------------------------------------------

    def _get_session(self, session_id: str) -> tuple[BrowserContext, Page]:
        session = self._sessions.get(session_id)
        if not session:
            raise ValueError(
                f"Session '{session_id}' not found. "
                f"Available: {list(self._sessions.keys())}"
            )
        return session

    def _get_page(self, session_id: str) -> Page:
        _, page = self._get_session(session_id)
        return page

    def _get_locator(self, session_id: str, ref: str) -> Locator | None:
        return self._ref_locators.get(session_id, {}).get(ref)

    async def _act(
        self, session_id: str, ref: str, method: str
    ) -> ActionResult:
        locator = self._get_locator(session_id, ref)
        if locator is None:
            return ActionResult(
                success=False,
                error=f"Unknown ref: {ref}. Call read_page() to get fresh refs.",
            )
        try:
            fn = getattr(locator, method)
            await fn(timeout=5000)
            page = self._get_page(session_id)
            await self._settle(page)
            return ActionResult(
                success=True,
                url=page.url,
                title=await page.title(),
            )
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    @staticmethod
    async def _settle(page: Page) -> None:
        """Wait for the page to settle after an action."""
        try:
            await page.wait_for_load_state(
                "networkidle", timeout=_SETTLE_TIMEOUT_MS
            )
        except Exception:
            pass  # Timeout is fine — some pages never reach networkidle
        await page.wait_for_timeout(_SETTLE_EXTRA_MS)

    async def _page_state(self, session_id: str) -> PageState:
        ctx, page = self._get_session(session_id)
        cookies = await ctx.cookies()
        return PageState(
            url=page.url,
            title=await page.title(),
            cookies=cookies,
        )


# ---------------------------------------------------------------------------
# Role mapping: accessibility role → Playwright AriaRole string
# ---------------------------------------------------------------------------

_ROLE_MAP: dict[str, str] = {
    "WebArea": "document",
    "RootWebArea": "document",
    "textbox": "textbox",
    "button": "button",
    "link": "link",
    "heading": "heading",
    "img": "img",
    "checkbox": "checkbox",
    "radio": "radio",
    "combobox": "combobox",
    "listbox": "listbox",
    "option": "option",
    "menuitem": "menuitem",
    "menuitemcheckbox": "menuitemcheckbox",
    "menuitemradio": "menuitemradio",
    "tab": "tab",
    "tabpanel": "tabpanel",
    "tree": "tree",
    "treeitem": "treeitem",
    "table": "table",
    "row": "row",
    "cell": "cell",
    "columnheader": "columnheader",
    "rowheader": "rowheader",
    "navigation": "navigation",
    "banner": "banner",
    "main": "main",
    "contentinfo": "contentinfo",
    "complementary": "complementary",
    "form": "form",
    "search": "search",
    "alert": "alert",
    "dialog": "dialog",
    "region": "region",
    "group": "group",
    "list": "list",
    "listitem": "listitem",
    "separator": "separator",
    "progressbar": "progressbar",
    "slider": "slider",
    "spinbutton": "spinbutton",
    "switch": "switch",
    "searchbox": "searchbox",
    "status": "status",
    "log": "log",
    "marquee": "marquee",
    "timer": "timer",
    "tooltip": "tooltip",
    "article": "article",
    "definition": "definition",
    "directory": "directory",
    "figure": "figure",
    "note": "note",
    "paragraph": "paragraph",
    "generic": "generic",
}
