"""Backend protocol — both PlaywrightBackend and ExtensionBackend implement this."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from huntersbrowser_auto.core.types import (
    ActionResult,
    PageSnapshot,
    PageState,
)


@runtime_checkable
class BrowserBackend(Protocol):
    """Abstract interface that every browser backend must implement.

    Two implementations:
      - PlaywrightBackend: headless Chromium via Playwright (Docker / CI)
      - ExtensionBackend: real browser via Chrome extension WebSocket
    """

    # -- Lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        """Initialize the backend (launch browser / connect to extension)."""
        ...

    async def stop(self) -> None:
        """Tear down the backend."""
        ...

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
        """Create an isolated browser session. Returns the session ID."""
        ...

    async def close_session(self, session_id: str) -> None:
        """Destroy a browser session and free resources."""
        ...

    # -- Navigation ----------------------------------------------------------

    async def navigate(self, session_id: str, url: str) -> PageState:
        """Navigate to a URL. Returns page state after load."""
        ...

    async def go_back(self, session_id: str) -> PageState:
        ...

    async def go_forward(self, session_id: str) -> PageState:
        ...

    async def reload(self, session_id: str) -> PageState:
        ...

    async def current_url(self, session_id: str) -> str:
        ...

    # -- Accessibility tree --------------------------------------------------

    async def snapshot(
        self,
        session_id: str,
        *,
        filter: str = "all",
        max_depth: int = 15,
    ) -> PageSnapshot:
        """Return the accessibility tree with ref IDs assigned.

        filter: "all" for every element, "interactive" for actionable only.
        """
        ...

    # -- Interaction ---------------------------------------------------------

    async def click(self, session_id: str, ref: str) -> ActionResult:
        ...

    async def double_click(self, session_id: str, ref: str) -> ActionResult:
        ...

    async def fill(self, session_id: str, ref: str, value: str) -> ActionResult:
        """Clear the input and type the value."""
        ...

    async def select(self, session_id: str, ref: str, option: str) -> ActionResult:
        """Select a dropdown option by visible text or value."""
        ...

    async def check(
        self, session_id: str, ref: str, checked: bool = True
    ) -> ActionResult:
        ...

    async def hover(self, session_id: str, ref: str) -> ActionResult:
        ...

    async def type_text(self, session_id: str, text: str) -> ActionResult:
        """Type text at the current cursor position."""
        ...

    async def press_key(self, session_id: str, key: str) -> ActionResult:
        """Press a keyboard key (e.g. 'Enter', 'Tab', 'Escape')."""
        ...

    async def scroll(
        self, session_id: str, direction: str = "down", amount: int = 3
    ) -> ActionResult:
        ...

    # -- Capture & evaluation ------------------------------------------------

    async def screenshot(
        self, session_id: str, *, full_page: bool = False
    ) -> bytes:
        """Capture a PNG screenshot."""
        ...

    async def execute_js(self, session_id: str, expression: str) -> Any:
        """Evaluate a JavaScript expression in the page context."""
        ...

    # -- Cookies -------------------------------------------------------------

    async def get_cookies(
        self, session_id: str, domain: str | None = None
    ) -> list[dict]:
        ...

    async def set_cookies(self, session_id: str, cookies: list[dict]) -> None:
        ...

    async def clear_cookies(self, session_id: str) -> None:
        ...
