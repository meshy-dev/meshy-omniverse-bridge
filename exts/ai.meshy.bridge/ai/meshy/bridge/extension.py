"""Kit extension lifecycle for the Meshy → Omniverse bridge.

This extension starts a small HTTP server on 127.0.0.1:<port> (default 5331).
The Meshy webapp POSTs a presigned `.usdz` download URL to `/import`; the
bridge downloads it, converts/references it into the current USD stage, and
returns success to the caller.
"""

from __future__ import annotations

import asyncio
import logging

import carb.settings
import omni.ext

from .server import MeshyBridgeServer

_LOGGER = logging.getLogger("ai.meshy.bridge")

_EXT_ID = "ai.meshy.bridge"
_SETTINGS_HOST = f"/exts/{_EXT_ID}/server/host"
_SETTINGS_PORT = f"/exts/{_EXT_ID}/server/port"


class MeshyBridgeExtension(omni.ext.IExt):
    """Public entry-point that Kit's extension manager instantiates."""

    def __init__(self) -> None:
        super().__init__()
        self._server: MeshyBridgeServer | None = None
        self._server_task: asyncio.Task[None] | None = None

    def on_startup(self, ext_id: str) -> None:  # noqa: D401 (Kit API)
        settings = carb.settings.get_settings()
        host = settings.get(_SETTINGS_HOST) or "127.0.0.1"
        port = int(settings.get(_SETTINGS_PORT) or 5331)

        self._server = MeshyBridgeServer(host=host, port=port)
        loop = asyncio.get_event_loop()
        self._server_task = loop.create_task(self._server.start())
        _LOGGER.info("Meshy bridge starting on %s:%s", host, port)

    def on_shutdown(self) -> None:  # noqa: D401 (Kit API)
        if self._server is not None:
            asyncio.ensure_future(self._server.stop())
            self._server = None
        if self._server_task is not None:
            self._server_task.cancel()
            self._server_task = None
        _LOGGER.info("Meshy bridge stopped")
