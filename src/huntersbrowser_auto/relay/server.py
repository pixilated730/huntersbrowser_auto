"""WebSocket relay server — the bridge between Python and the Chrome extension.

Architecture:
  1. Python starts this server on ws://localhost:8696
  2. Chrome extension connects as a WebSocket client
  3. Python sends commands through the server → extension
  4. Extension sends results back through the server → Python

The server maintains two types of connections:
  - Extension connection: the Chrome extension (exactly one)
  - API connections: Python clients sending commands

Protocol:
  Python → Server → Extension:
    {"id": "msg_1", "action": "read_page", "params": {"session_id": "tab_123"}}

  Extension → Server → Python:
    {"id": "msg_1", "result": {...}}
    or
    {"id": "msg_1", "error": "..."}
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

try:
    import websockets
    from websockets.asyncio.server import serve as ws_serve
    from websockets.asyncio.server import ServerConnection
except ImportError:
    websockets = None  # type: ignore[assignment]
    ws_serve = None  # type: ignore[assignment]


class RelayServer:
    """WebSocket relay between Python API callers and the Chrome extension."""

    def __init__(self, host: str = "localhost", port: int = 8696) -> None:
        if websockets is None:
            raise ImportError(
                "websockets is required. Install: pip install huntersbrowser_auto[extension]"
            )
        self.host = host
        self.port = port

        # The single extension connection
        self._extension_ws: ServerConnection | None = None
        self._extension_connected = asyncio.Event()

        # Pending responses: msg_id → Future
        self._pending: dict[str, asyncio.Future[dict]] = {}

        # Server instance
        self._server: Any = None
        self._serve_task: asyncio.Task | None = None

    # -- Lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        """Start the WebSocket server."""
        self._server = await ws_serve(
            self._handle_connection,
            self.host,
            self.port,
        )
        logger.info("Relay server listening on ws://%s:%d", self.host, self.port)
        logger.info(
            "Waiting for Chrome extension to connect... "
            "Load the extension from: extension/ directory"
        )

    async def stop(self) -> None:
        """Shut down the relay server."""
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._extension_ws = None
        self._extension_connected.clear()
        # Fail all pending
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(RuntimeError("Server shutting down"))
        self._pending.clear()
        logger.info("Relay server stopped")

    async def wait_for_extension(self, timeout: float = 60.0) -> bool:
        """Wait until the Chrome extension connects."""
        try:
            await asyncio.wait_for(self._extension_connected.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for extension connection")
            return False

    @property
    def extension_connected(self) -> bool:
        return self._extension_ws is not None

    # -- Send commands to extension ------------------------------------------

    async def send_command(
        self,
        action: str,
        params: dict | None = None,
        *,
        timeout: float = 30.0,
        msg_id: str | None = None,
    ) -> dict:
        """Send a command to the extension and wait for the response."""
        if not self._extension_ws:
            raise RuntimeError(
                "Extension not connected. Load the extension in Chrome/Brave "
                "and ensure it connects to ws://localhost:8696"
            )

        import uuid
        mid = msg_id or uuid.uuid4().hex[:12]
        fut: asyncio.Future[dict] = asyncio.get_event_loop().create_future()
        self._pending[mid] = fut

        payload = json.dumps({
            "id": mid,
            "action": action,
            "params": params or {},
        })
        await self._extension_ws.send(payload)

        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(f"Command '{action}' timed out after {timeout}s")
        finally:
            self._pending.pop(mid, None)

    # -- Connection handler --------------------------------------------------

    async def _handle_connection(self, ws: ServerConnection) -> None:
        """Handle an incoming WebSocket connection."""
        # First message should identify the client type
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            msg = json.loads(raw)
        except Exception as e:
            logger.warning("Failed to read handshake: %s", e)
            return

        client_type = msg.get("type", "")

        if client_type == "extension":
            await self._handle_extension(ws, msg)
        elif client_type == "api":
            await self._handle_api_client(ws, msg)
        else:
            # Assume it's the extension if it sends a registration message
            if "extensionId" in msg or client_type == "extension":
                await self._handle_extension(ws, msg)
            else:
                logger.warning("Unknown client type: %s", client_type)

    async def _handle_extension(self, ws: ServerConnection, handshake: dict) -> None:
        """Handle the Chrome extension connection."""
        self._extension_ws = ws
        self._extension_connected.set()
        ext_id = handshake.get("extensionId", "unknown")
        logger.info("Chrome extension connected (id: %s)", ext_id)

        try:
            async for raw_msg in ws:
                try:
                    msg = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue

                msg_id = msg.get("id")
                if msg_id and msg_id in self._pending:
                    fut = self._pending.pop(msg_id)
                    if "error" in msg:
                        fut.set_exception(RuntimeError(msg["error"]))
                    else:
                        fut.set_result(msg.get("result", {}))
                else:
                    # Unsolicited message from extension (events, logs)
                    logger.debug("Extension event: %s", msg)

        except websockets.exceptions.ConnectionClosed:
            logger.info("Extension disconnected")
        finally:
            self._extension_ws = None
            self._extension_connected.clear()
            # Fail all pending commands
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("Extension disconnected"))
            self._pending.clear()

    async def _handle_api_client(self, ws: ServerConnection, handshake: dict) -> None:
        """Handle a Python API client connection (for microservice mode)."""
        logger.info("API client connected")
        try:
            async for raw_msg in ws:
                try:
                    msg = json.loads(raw_msg)
                except json.JSONDecodeError:
                    await ws.send(json.dumps({"error": "Invalid JSON"}))
                    continue

                action = msg.get("action")
                params = msg.get("params", {})
                msg_id = msg.get("id", "")

                try:
                    result = await self.send_command(action, params, msg_id=msg_id)
                    await ws.send(json.dumps({"id": msg_id, "result": result}))
                except Exception as e:
                    await ws.send(json.dumps({"id": msg_id, "error": str(e)}))

        except websockets.exceptions.ConnectionClosed:
            logger.info("API client disconnected")


async def run_relay(host: str = "localhost", port: int = 8696) -> RelayServer:
    """Convenience: start the relay server and return it."""
    server = RelayServer(host, port)
    await server.start()
    return server
