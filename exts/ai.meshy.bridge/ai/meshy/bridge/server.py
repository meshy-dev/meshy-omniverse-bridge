"""aiohttp HTTP server implementing the Meshy Send-To bridge contract.

Endpoints
---------
GET  /status  → `{"status": "ok", "dcc": "omniverse", "version": "0.1.0"}`
POST /import  → body: `{"url": str, "format": "usdz"|"glb"|..., "name"?: str,
                        "simReady"?: {...}}`
                response: `{"status": "ok", "prim": str}` on success,
                          `{"status": "error", "message": str}` on failure

The optional `simReady` field carries user-chosen physics parameters from the
Sim-Ready dialog in the Meshy webapp; when present, the importer applies
UsdPhysics RigidBody / Mass / Collision / Material schemas after attaching
the reference. See README.md for the full payload schema.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from aiohttp import web

from .importer import import_asset_into_stage

_LOGGER = logging.getLogger("ai.meshy.bridge.server")

_VERSION = "0.1.0"

_CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Accept",
    "Access-Control-Max-Age": "600",
}


@web.middleware
async def _cors_middleware(
    request: web.Request, handler
) -> web.StreamResponse:
    response = await handler(request)
    for key, value in _CORS_HEADERS.items():
        response.headers[key] = value
    return response


async def _handle_preflight(_request: web.Request) -> web.Response:
    return web.Response(status=204, headers=_CORS_HEADERS)


@dataclass
class MeshyBridgeServer:
    host: str = "127.0.0.1"
    port: int = 5331

    def __post_init__(self) -> None:
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

    async def start(self) -> None:
        app = web.Application(middlewares=[_cors_middleware])
        app.router.add_get("/status", self._handle_status)
        app.router.add_post("/import", self._handle_import)
        # Preflight for POST /import (JSON body triggers a CORS preflight).
        app.router.add_options("/status", _handle_preflight)
        app.router.add_options("/import", _handle_preflight)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()

        self._runner = runner
        self._site = site
        _LOGGER.info("Meshy bridge listening on http://%s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._site is not None:
            await self._site.stop()
            self._site = None
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # ---- handlers -----------------------------------------------------

    async def _handle_status(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {"status": "ok", "dcc": "omniverse", "version": _VERSION}
        )

    async def _handle_import(self, request: web.Request) -> web.Response:
        try:
            payload: dict[str, Any] = await request.json()
        except Exception as exc:  # pragma: no cover - aiohttp edge cases
            return web.json_response(
                {"status": "error", "message": f"invalid JSON body: {exc}"},
                status=400,
            )

        url = payload.get("url")
        fmt = (payload.get("format") or "usdz").lower()
        name = payload.get("name") or ""
        sim_ready = payload.get("simReady", payload.get("sim_ready"))

        if not url or not isinstance(url, str):
            return web.json_response(
                {"status": "error", "message": "missing 'url' field"},
                status=400,
            )

        if sim_ready is not None and not isinstance(sim_ready, dict):
            return web.json_response(
                {"status": "error", "message": "simReady must be an object"},
                status=400,
            )

        try:
            prim_path = await import_asset_into_stage(
                url=url, fmt=fmt, name=name, sim_ready=sim_ready
            )
        except ValueError as exc:
            _LOGGER.warning("invalid import request: %s", exc)
            return web.json_response(
                {"status": "error", "message": str(exc)},
                status=400,
            )
        except Exception as exc:  # noqa: BLE001 — surface all errors to the client
            _LOGGER.exception("import failed")
            return web.json_response(
                {"status": "error", "message": str(exc)},
                status=500,
            )

        return web.json_response({"status": "ok", "prim": prim_path})
