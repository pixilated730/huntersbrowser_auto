"""Cookie and session persistence across tools."""

from __future__ import annotations

from huntersbrowser_auto.core.protocol import BrowserBackend


class SessionManager:
    """Manage cookies and session state across browser sessions."""

    def __init__(self, backend: BrowserBackend) -> None:
        self._backend = backend

    async def get_cookies(
        self, session_id: str, domain: str | None = None
    ) -> list[dict]:
        return await self._backend.get_cookies(session_id, domain)

    async def set_cookies(self, session_id: str, cookies: list[dict]) -> None:
        await self._backend.set_cookies(session_id, cookies)

    async def clear_cookies(self, session_id: str) -> None:
        await self._backend.clear_cookies(session_id)

    async def export_cookies(
        self, session_id: str, *, format: str = "json"
    ) -> str:
        """Export cookies as JSON or Netscape format."""
        cookies = await self.get_cookies(session_id)
        if format == "json":
            import json
            return json.dumps(cookies, indent=2)
        elif format == "netscape":
            lines = ["# Netscape HTTP Cookie File"]
            for c in cookies:
                domain = c.get("domain", "")
                flag = "TRUE" if domain.startswith(".") else "FALSE"
                path = c.get("path", "/")
                secure = "TRUE" if c.get("secure") else "FALSE"
                expires = str(int(c.get("expires", 0)))
                name = c.get("name", "")
                value = c.get("value", "")
                lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{expires}\t{name}\t{value}")
            return "\n".join(lines)
        else:
            raise ValueError(f"Unknown format: {format}")

    async def import_cookies(
        self, session_id: str, data: str | list[dict]
    ) -> None:
        """Import cookies from JSON string or list of dicts."""
        if isinstance(data, str):
            import json
            cookies = json.loads(data)
        else:
            cookies = data
        await self.set_cookies(session_id, cookies)
