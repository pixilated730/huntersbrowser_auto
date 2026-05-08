"""Chrome extension backend — controls a real browser via WebSocket relay.

Architecture:
  Python (this file)  →  RelayServer (relay/server.py)  →  Chrome Extension
                     ws://localhost:8696

The RelayServer is started by this backend. The Chrome extension connects
to it as a client. Commands flow through the relay to the extension's
content script, which interacts with the DOM via the accessibility tree.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from huntersbrowser_auto.core.types import (
    AccessibilityNode,
    ActionResult,
    PageSnapshot,
    PageState,
)

logger = logging.getLogger(__name__)


class ExtensionBackend:
    """Controls a real browser via Chrome extension + WebSocket relay.

    Usage:
        backend = ExtensionBackend()
        await backend.start()  # Starts relay server, waits for extension
        # ... use like any other backend ...
        await backend.stop()
    """

    def __init__(
        self,
        *,
        host: str = "localhost",
        port: int = 8696,
        timeout: float = 30.0,
        wait_for_extension: bool = True,
        extension_timeout: float = 60.0,
        # Legacy param for compatibility
        ws_url: str | None = None,
    ):
        self._host = host
        self._port = port
        self._timeout = timeout
        self._wait_for_extension = wait_for_extension
        self._extension_timeout = extension_timeout
        self._relay: Any = None  # RelayServer instance

    # -- Lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        from huntersbrowser_auto.relay.server import RelayServer

        self._relay = RelayServer(self._host, self._port)
        await self._relay.start()

        if self._wait_for_extension:
            logger.info(
                "Waiting for Chrome extension to connect "
                "(load extension from extension/ directory)..."
            )
            connected = await self._relay.wait_for_extension(self._extension_timeout)
            if not connected:
                raise TimeoutError(
                    f"Chrome extension did not connect within {self._extension_timeout}s. "
                    f"Load the extension in Chrome/Brave and ensure it connects to "
                    f"ws://{self._host}:{self._port}"
                )
            logger.info("Extension connected! Ready to automate.")

    async def stop(self) -> None:
        if self._relay:
            await self._relay.stop()
            self._relay = None
        logger.info("ExtensionBackend stopped")

    # -- Internal messaging --------------------------------------------------

    async def _send(self, action: str, **params: Any) -> dict:
        """Send a command to the extension via the relay server."""
        if not self._relay:
            raise RuntimeError("Not started. Call start() first.")
        return await self._relay.send_command(
            action, params, timeout=self._timeout
        )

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
        """For extension mode, session_id maps to a browser tab ID."""
        result = await self._send(
            "create_session",
            session_id=session_id,
            cookies=cookies,
            viewport=viewport,
        )
        return result.get("session_id", session_id or "default")

    async def close_session(self, session_id: str) -> None:
        await self._send("close_session", session_id=session_id)

    # -- Navigation ----------------------------------------------------------

    async def navigate(self, session_id: str, url: str) -> PageState:
        result = await self._send("navigate", session_id=session_id, url=url)
        return PageState(**result)

    async def go_back(self, session_id: str) -> PageState:
        result = await self._send("go_back", session_id=session_id)
        return PageState(**result)

    async def go_forward(self, session_id: str) -> PageState:
        result = await self._send("go_forward", session_id=session_id)
        return PageState(**result)

    async def reload(self, session_id: str) -> PageState:
        result = await self._send("reload", session_id=session_id)
        return PageState(**result)

    async def current_url(self, session_id: str) -> str:
        result = await self._send("current_url", session_id=session_id)
        return result.get("url", "")

    # -- Accessibility tree --------------------------------------------------

    async def snapshot(
        self,
        session_id: str,
        *,
        filter: str = "all",
        max_depth: int = 15,
    ) -> PageSnapshot:
        result = await self._send(
            "read_page",
            session_id=session_id,
            filter=filter,
            max_depth=max_depth,
        )
        return _parse_snapshot(result)

    # -- Interaction ---------------------------------------------------------

    async def click(self, session_id: str, ref: str) -> ActionResult:
        result = await self._send("click", session_id=session_id, ref=ref)
        return ActionResult(**result)

    async def double_click(self, session_id: str, ref: str) -> ActionResult:
        result = await self._send("double_click", session_id=session_id, ref=ref)
        return ActionResult(**result)

    async def fill(self, session_id: str, ref: str, value: str) -> ActionResult:
        result = await self._send("fill", session_id=session_id, ref=ref, value=value)
        return ActionResult(**result)

    async def select(self, session_id: str, ref: str, option: str) -> ActionResult:
        result = await self._send("select", session_id=session_id, ref=ref, option=option)
        return ActionResult(**result)

    async def check(
        self, session_id: str, ref: str, checked: bool = True
    ) -> ActionResult:
        result = await self._send("check", session_id=session_id, ref=ref, checked=checked)
        return ActionResult(**result)

    async def hover(self, session_id: str, ref: str) -> ActionResult:
        result = await self._send("hover", session_id=session_id, ref=ref)
        return ActionResult(**result)

    async def type_text(self, session_id: str, text: str) -> ActionResult:
        result = await self._send("type_text", session_id=session_id, text=text)
        return ActionResult(**result)

    async def press_key(self, session_id: str, key: str) -> ActionResult:
        result = await self._send("press_key", session_id=session_id, key=key)
        return ActionResult(**result)

    async def scroll(
        self, session_id: str, direction: str = "down", amount: int = 3
    ) -> ActionResult:
        result = await self._send(
            "scroll", session_id=session_id, direction=direction, amount=amount
        )
        return ActionResult(**result)

    # -- Capture & evaluation ------------------------------------------------

    async def screenshot(
        self, session_id: str, *, full_page: bool = False
    ) -> bytes:
        import base64

        result = await self._send(
            "screenshot", session_id=session_id, full_page=full_page
        )
        b64 = result.get("data", "")
        return base64.b64decode(b64)

    async def execute_js(self, session_id: str, expression: str) -> Any:
        result = await self._send(
            "execute_js", session_id=session_id, expression=expression
        )
        return result.get("value")

    # -- Cookies -------------------------------------------------------------

    async def get_cookies(
        self, session_id: str, domain: str | None = None
    ) -> list[dict]:
        result = await self._send(
            "get_cookies", session_id=session_id, domain=domain
        )
        return result.get("cookies", [])

    async def set_cookies(self, session_id: str, cookies: list[dict]) -> None:
        await self._send("set_cookies", session_id=session_id, cookies=cookies)

    async def clear_cookies(self, session_id: str) -> None:
        await self._send("clear_cookies", session_id=session_id)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_snapshot(data: dict) -> PageSnapshot:
    """Parse a raw dict from the extension into a PageSnapshot."""
    tree_data = data.get("tree")
    tree = _parse_node(tree_data) if tree_data else None

    nodes: list[AccessibilityNode] = []
    if tree:
        _flatten(tree, nodes)

    return PageSnapshot(
        url=data.get("url", ""),
        title=data.get("title", ""),
        nodes=nodes,
        tree=tree,
        interactive_count=sum(1 for n in nodes if n.is_interactive),
        total_count=len(nodes),
    )


def _parse_node(data: dict, depth: int = 0) -> AccessibilityNode:
    children = [
        _parse_node(c, depth + 1)
        for c in data.get("children", [])
    ]
    return AccessibilityNode(
        ref=data.get("ref", ""),
        role=data.get("role", ""),
        name=data.get("name", ""),
        value=data.get("value"),
        description=data.get("description"),
        focused=data.get("focused", False),
        checked=data.get("checked"),
        selected=data.get("selected"),
        expanded=data.get("expanded"),
        required=data.get("required"),
        disabled=data.get("disabled"),
        level=data.get("level"),
        depth=depth,
        children=children,
    )


def _flatten(node: AccessibilityNode, result: list[AccessibilityNode]) -> None:
    result.append(node)
    for child in node.children:
        _flatten(child, result)
