"""Shared fixtures: a fake OctoPrint HTTP API served by aiohttp (localhost only)."""

import json

import pytest
from aiohttp import web

from octoprint_filaman.driver import Driver

API_KEY = "SECRET-OCTOPRINT-KEY-123"


class FakeOctoPrint:
    """Minimal stand-in for OctoPrint with the FilaMan plugin installed."""

    def __init__(self, tools=1):
        self.spools = {n: None for n in range(tools)}
        self.configured = True
        self.installed = True
        self.filaman_connected = True
        self.filaman_error = None
        self.auth_status = None  # force 401/403 on everything
        self.post_status = None  # force an error status on POST
        self.requests = []  # (method, path, key header, json body)
        self.base_url = ""
        self._runner = None

    def state(self):
        return {
            "configured": self.configured,
            "connected": self.filaman_connected,
            "error": self.filaman_error,
            "tools": [
                {
                    "tool": n,
                    "spool": None if s is None else {"id": s, "name": f"Spool {s}"},
                    "spool_id": s,
                    "used_mm": 0.0,
                }
                for n, s in sorted(self.spools.items())
            ],
        }

    async def _handle(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else None
        self.requests.append(
            (request.method, request.path, request.headers.get("X-Api-Key"), body)
        )
        if self.auth_status:
            return web.Response(status=self.auth_status, text="Forbidden")
        if not self.installed:
            return web.Response(status=404, text="<html>Not Found</html>", content_type="text/html")
        if request.method == "GET" and request.path == "/plugin/filaman/state":
            return web.json_response(self.state())
        if request.method == "POST" and request.path.startswith("/plugin/filaman/tools/"):
            if self.post_status:
                return web.json_response(
                    {"error": {"code": "x", "message": "FilaMan not reachable"}},
                    status=self.post_status,
                )
            tool = int(request.path.split("/")[4])
            if tool not in self.spools:
                return web.json_response({"error": {"code": "bad_request", "message": "bad tool"}}, status=400)
            sid = body.get("spool_id")
            if sid == 404:
                return web.json_response(
                    {"error": {"code": "not_found", "message": "Spool 404 not found"}}, status=404
                )
            self.spools[tool] = sid
            return web.json_response(self.state())
        return web.Response(status=404, text="nope")

    async def start(self):
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = self._runner.addresses[0][1]
        self.base_url = f"http://127.0.0.1:{port}"

    async def stop(self):
        if self._runner:
            await self._runner.cleanup()


@pytest.fixture
async def octoprint():
    fake = FakeOctoPrint(tools=1)
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
def make_driver(octoprint):
    """Build drivers wired to the fake; returns (driver, events)."""
    created = []

    def factory(**overrides):
        events = []
        config = {
            "octoprint_url": octoprint.base_url,
            "api_key": API_KEY,
            "poll_interval_seconds": 3,
            "request_timeout_seconds": 5,
        }
        config.update(overrides)
        driver = Driver(7, config, events.append)
        created.append(driver)
        return driver, events

    yield factory
