"""Browser console log capture."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ConsoleMessage:
    level: str  # "log", "info", "warn", "error", "debug"
    text: str
    url: str = ""
    timestamp: float = 0.0


class ConsoleCapture:
    """Captures browser console messages."""

    def __init__(self) -> None:
        self._messages: dict[str, list[ConsoleMessage]] = {}
        self._active: dict[str, bool] = {}

    def start(self, session_id: str) -> None:
        self._messages[session_id] = []
        self._active[session_id] = True

    def stop(self, session_id: str) -> None:
        self._active[session_id] = False

    def clear(self, session_id: str) -> None:
        self._messages[session_id] = []

    def on_console(self, session_id: str, msg: object) -> None:
        """Hook for Playwright page.on('console') events."""
        if not self._active.get(session_id):
            return
        try:
            self._messages.setdefault(session_id, []).append(
                ConsoleMessage(
                    level=getattr(msg, "type", "log"),
                    text=getattr(msg, "text", str(msg)),
                    url=getattr(getattr(msg, "location", None), "url", ""),
                    timestamp=time.time(),
                )
            )
        except Exception as e:
            logger.debug("Failed to capture console message: %s", e)

    def get_messages(
        self,
        session_id: str,
        *,
        level: str | None = None,
        pattern: str | None = None,
        limit: int = 100,
    ) -> list[ConsoleMessage]:
        msgs = self._messages.get(session_id, [])
        if level:
            msgs = [m for m in msgs if m.level == level]
        if pattern:
            regex = re.compile(pattern, re.IGNORECASE)
            msgs = [m for m in msgs if regex.search(m.text)]
        return msgs[-limit:]
