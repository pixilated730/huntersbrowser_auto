"""JavaScript execution wrapper."""

from __future__ import annotations

from typing import Any

from huntersbrowser_auto.core.protocol import BrowserBackend


class JSExecutor:
    """Execute JavaScript in the browser page context."""

    def __init__(self, backend: BrowserBackend) -> None:
        self._backend = backend

    async def evaluate(self, session_id: str, expression: str) -> Any:
        """Evaluate JS expression and return the result."""
        return await self._backend.execute_js(session_id, expression)

    async def evaluate_many(
        self, session_id: str, expressions: list[str]
    ) -> list[Any]:
        """Evaluate multiple expressions sequentially."""
        results = []
        for expr in expressions:
            result = await self._backend.execute_js(session_id, expr)
            results.append(result)
        return results
