"""Network request/response capture and curl generation."""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlparse

from huntersbrowser_auto.core.types import CapturedRequest

logger = logging.getLogger(__name__)


class NetworkCapture:
    """Captures network requests from a Playwright page."""

    def __init__(self) -> None:
        # session_id → list of captured requests
        self._requests: dict[str, list[CapturedRequest]] = {}
        self._active: dict[str, bool] = {}

    def start(self, session_id: str) -> None:
        self._requests[session_id] = []
        self._active[session_id] = True

    def stop(self, session_id: str) -> None:
        self._active[session_id] = False

    def clear(self, session_id: str) -> None:
        self._requests[session_id] = []

    def is_active(self, session_id: str) -> bool:
        return self._active.get(session_id, False)

    def get_requests(
        self,
        session_id: str,
        *,
        url_pattern: str | None = None,
        method: str | None = None,
    ) -> list[CapturedRequest]:
        reqs = self._requests.get(session_id, [])
        if url_pattern:
            reqs = [r for r in reqs if url_pattern in r.url]
        if method:
            reqs = [r for r in reqs if r.method.upper() == method.upper()]
        return reqs

    def on_request(self, session_id: str, request: Any) -> None:
        """Hook for Playwright page.on('request') events."""
        if not self._active.get(session_id):
            return
        try:
            captured = CapturedRequest(
                url=request.url,
                method=request.method,
                headers=dict(request.headers or {}),
                post_data=request.post_data,
                resource_type=request.resource_type,
                timestamp=time.time(),
            )
            self._requests.setdefault(session_id, []).append(captured)
        except Exception as e:
            logger.debug("Failed to capture request: %s", e)

    def on_response(self, session_id: str, response: Any) -> None:
        """Hook for Playwright page.on('response') events."""
        if not self._active.get(session_id):
            return
        try:
            # Update the matching request with response info
            for req in reversed(self._requests.get(session_id, [])):
                if req.url == response.url and req.status is None:
                    req.status = response.status
                    req.response_headers = dict(response.headers or {})
                    break
        except Exception as e:
            logger.debug("Failed to capture response: %s", e)

    @staticmethod
    def to_curl(req: CapturedRequest) -> str:
        """Convert a captured request to a curl command."""
        parts = [f"curl -X {req.method}"]

        for k, v in req.headers.items():
            if k.lower() in ("host", "content-length", "connection"):
                continue
            parts.append(f"-H '{k}: {v}'")

        if req.post_data:
            escaped = req.post_data.replace("'", "'\\''")
            parts.append(f"-d '{escaped}'")

        parts.append(f"'{req.url}'")
        return " \\\n  ".join(parts)

    def to_curl_all(
        self, session_id: str, *, limit: int = 10
    ) -> list[str]:
        """Generate curl commands for captured requests."""
        reqs = self._requests.get(session_id, [])
        # Filter to interesting requests (skip static assets)
        interesting = [
            r for r in reqs
            if r.resource_type in ("fetch", "xhr", "document", "")
            and not _is_static(r.url)
        ]
        return [self.to_curl(r) for r in interesting[:limit]]


def _is_static(url: str) -> bool:
    """Check if a URL is for a static asset."""
    path = urlparse(url).path.lower()
    return any(
        path.endswith(ext)
        for ext in (".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg",
                     ".ico", ".woff", ".woff2", ".ttf", ".eot", ".map")
    )
