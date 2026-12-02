"""OctoPrint FilaMan driver.

Shows the tools of an OctoPrint printer and the spools loaded into them in
FilaMan's slot view, and lets the user assign a spool to a tool from FilaMan.

All data comes from the OctoPrint plugin "FilaMan" (identifier ``filaman``),
which has to be installed in OctoPrint and connected to the same FilaMan
server. This driver only talks to that plugin's HTTP API:

* ``GET  /plugin/filaman/state``              (OctoPrint permission STATUS)
* ``POST /plugin/filaman/tools/<n>/spool``    (permission "Manage FilaMan")

IMPORTANT, by design: this driver NEVER moves spools between FilaMan locations
and NEVER books filament consumption. The OctoPrint plugin already does both
(it moves spools to the configured location and books usage while printing).
Doing either here as well would double-book consumption and fight over the
spool location. The driver only mirrors the tool/spool assignment.

Slot mapping: every OctoPrint tool N becomes one toolhead slot with
``slot_index`` ``"0-N"`` (ams_id 0, tray_id N), the same convention the
Moonraker driver uses for toolheads. The FilaMan frontend therefore sends
``send_filament_to_tray`` with ``ams_id=0, tray_id=N``.
"""

import asyncio
import contextlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse

from app.plugins.base import BaseDriver

logger = logging.getLogger(__name__)

STATE_PATH = "/plugin/filaman/state"
TOOL_SPOOL_PATH = "/plugin/filaman/tools/{tool}/spool"

NOT_INSTALLED_MESSAGE = "FilaMan plugin not installed in OctoPrint"
NOT_CONFIGURED_MESSAGE = (
    "The FilaMan plugin in OctoPrint is installed but not configured "
    "(enter the FilaMan address and API key in its settings)"
)

DEFAULT_POLL_INTERVAL = 10
MIN_POLL_INTERVAL = 3
MAX_POLL_INTERVAL = 300
DEFAULT_REQUEST_TIMEOUT = 10
MIN_REQUEST_TIMEOUT = 1
MAX_REQUEST_TIMEOUT = 120


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


class OctoPrintError(RuntimeError):
    """A failed OctoPrint request with a message that is safe to show."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Driver(BaseDriver):
    driver_key = "octoprint_filaman"

    def __init__(
        self,
        printer_id: int,
        config: dict[str, Any],
        emitter: Callable[[dict[str, Any]], None],
    ):
        super().__init__(printer_id, config, emitter)
        self._url = str(config.get("octoprint_url") or "").strip().rstrip("/")
        self._api_key = str(config.get("api_key") or "").strip()
        verify = config.get("verify_tls", True)
        self._verify_tls = verify if isinstance(verify, bool) else True
        self._poll_interval = _clamp_int(
            config.get("poll_interval_seconds"),
            DEFAULT_POLL_INTERVAL,
            MIN_POLL_INTERVAL,
            MAX_POLL_INTERVAL,
        )
        self._request_timeout = _clamp_int(
            config.get("request_timeout_seconds"),
            DEFAULT_REQUEST_TIMEOUT,
            MIN_REQUEST_TIMEOUT,
            MAX_REQUEST_TIMEOUT,
        )

        # tool number -> spool id (or None), as last reported by OctoPrint.
        self._tools: dict[int, int | None] = {}
        # Tools that existed earlier in this run but are gone now. They are
        # reported once more per update with is_active False so FilaMan
        # deactivates the slots (and clears their spool link).
        self._retired: set[int] = set()
        self._last_signature: tuple | None = None
        self._need_emit = True
        self._last_reported_connected: bool | None = None

        self._connected = False
        self._last_error: str | None = None
        self._last_success_at: str | None = None
        # Spool assignments still work while OctoPrint cannot reach FilaMan, so
        # that condition is reported separately from the driver's own link.
        self._filaman_connected: bool | None = None
        self._filaman_error: str | None = None
        self._poll_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ config

    def validate_config(self) -> None:
        parsed = urlparse(self._url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("octoprint_url must be a valid http(s) URL")
        if parsed.username or parsed.password:
            raise ValueError(
                "octoprint_url must not contain credentials; use the api_key field"
            )

    # -------------------------------------------------------------- HTTP

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["X-Api-Key"] = self._api_key
        return headers

    def _sanitize(self, text: str) -> str:
        """Never let the API key leak into errors, health or logs."""
        if self._api_key:
            text = text.replace(self._api_key, "***")
        return text

    async def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One request to OctoPrint. Returns the JSON object or raises OctoPrintError.

        Redirects are never followed: a redirect on a POST would re-send the
        API key and body to wherever it points (and often turns into a GET).
        """
        import aiohttp

        url = f"{self._url}{path}"
        timeout = aiohttp.ClientTimeout(total=self._request_timeout)
        self.log_debug("out", f"{method} {path}", body)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(
                    method,
                    url,
                    headers=self._headers(),
                    json=body,
                    allow_redirects=False,
                    ssl=None if self._verify_tls else False,
                ) as response:
                    text = await response.text()
                    status = response.status
        except asyncio.TimeoutError:
            raise OctoPrintError(
                f"OctoPrint did not answer within {self._request_timeout} s"
            ) from None
        except aiohttp.ClientSSLError as exc:
            raise OctoPrintError(
                self._sanitize(
                    f"TLS error talking to OctoPrint ({exc}); "
                    "check the certificate or switch off TLS verification"
                )
            ) from None
        except aiohttp.ClientError as exc:
            raise OctoPrintError(
                self._sanitize(f"OctoPrint is not reachable at {self._url}: {exc}")
            ) from None

        payload: Any = None
        if text:
            try:
                payload = json.loads(text)
            except ValueError:
                payload = None
        self.log_debug("in", f"{method} {path} -> {status}", payload)

        if 300 <= status < 400:
            raise OctoPrintError(
                f"OctoPrint answered with a redirect (HTTP {status}); "
                "check the URL (http vs https, /prefix)",
                status,
            )
        if status >= 400:
            raise OctoPrintError(self._http_error_message(method, status, payload), status)
        if not isinstance(payload, dict):
            raise OctoPrintError(
                "OctoPrint answered with something that is not JSON; "
                "is the URL really OctoPrint?",
                status,
            )
        return payload

    @staticmethod
    def _plugin_error_message(payload: Any) -> str | None:
        """Message of the OctoPrint plugin's ``{error:{code,message}}`` body."""
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict) and error.get("message"):
                return str(error["message"])
            if isinstance(error, str) and error:
                return error
        return None

    def _http_error_message(self, method: str, status: int, payload: Any) -> str:
        plugin_message = self._plugin_error_message(payload)
        if status in (401, 403):
            need = (
                "the \"Manage FilaMan\" permission"
                if method != "GET"
                else "the Status permission"
            )
            return self._sanitize(
                f"OctoPrint rejected the request (HTTP {status}): "
                f"check the API key; its user needs {need}"
            )
        if status == 404:
            # The plugin's own 404 (unknown spool) carries its error body. A
            # missing route (plugin not installed) is OctoPrint's plain 404.
            if plugin_message:
                return self._sanitize(plugin_message)
            return NOT_INSTALLED_MESSAGE
        if plugin_message:
            return self._sanitize(f"OctoPrint FilaMan plugin: {plugin_message}")
        return f"OctoPrint answered with HTTP {status}"

    # ------------------------------------------------------------- state

    @staticmethod
    def _parse_spool_id(raw: Any) -> int | None:
        if raw is None or isinstance(raw, bool):
            return None
        try:
            value = int(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if value > 0 else None

    def _parse_tools(self, state: dict[str, Any]) -> dict[int, int | None]:
        tools: dict[int, int | None] = {}
        raw_tools = state.get("tools")
        if not isinstance(raw_tools, list):
            raise OctoPrintError(
                "OctoPrint FilaMan plugin returned an unexpected state (no tools list)"
            )
        for item in raw_tools:
            if not isinstance(item, dict):
                continue
            tool = item.get("tool")
            if isinstance(tool, bool) or not isinstance(tool, int) or tool < 0:
                continue
            spool_id = self._parse_spool_id(item.get("spool_id"))
            if spool_id is None and isinstance(item.get("spool"), dict):
                spool_id = self._parse_spool_id(item["spool"].get("id"))
            tools[tool] = spool_id
        return tools

    def _build_slots(self) -> list[dict[str, Any]]:
        slots: list[dict[str, Any]] = []
        for tool in sorted(self._tools):
            spool_id = self._tools[tool]
            slots.append(
                {
                    "slot_index": f"0-{tool}",
                    "slot_name": f"Tool {tool}",
                    "slot_kind": "toolhead",
                    "tray_info_idx": "",
                    "tray_type": "",
                    "tray_color": "",
                    "present": spool_id is not None,
                    "spool_id": spool_id,
                }
            )
        for tool in sorted(self._retired - set(self._tools)):
            slots.append(
                {
                    "slot_index": f"0-{tool}",
                    "slot_name": f"Tool {tool}",
                    "slot_kind": "toolhead",
                    "tray_info_idx": "",
                    "tray_type": "",
                    "tray_color": "",
                    "present": False,
                    "spool_id": None,
                    "is_active": False,
                }
            )
        return slots

    def _build_ams_info(self) -> dict[str, Any]:
        # Toolheads are not AMS units: an empty unit list is the correct
        # snapshot and keeps the manager from treating tools as unplugged bays.
        return {
            "ams_count": 0,
            "ams_type": "OctoPrint",
            "slot_count": len(self._tools),
            "external_spool": False,
            "ams_units": [],
        }

    def _emit_slots_update(self) -> None:
        slots = self._build_slots()
        if not slots:
            return
        self.emit(
            {
                "event_type": "slots_update",
                "slots": slots,
                "ams_info": self._build_ams_info(),
                # Spools are reported per slot; there is no printer-wide one.
                "active_spool_id": None,
            }
        )

    def _apply_tools(self, tools: dict[int, int | None]) -> None:
        """Adopt new tool data and emit slots_update when something changed."""
        self._retired |= set(self._tools) - set(tools)
        self._retired -= set(tools)
        self._tools = tools
        signature = (
            tuple(sorted(tools.items())),
            tuple(sorted(self._retired)),
        )
        if self._need_emit or signature != self._last_signature:
            self._last_signature = signature
            self._need_emit = False
            self._emit_slots_update()

    def _emit_connection(self) -> None:
        """Heartbeat for the UI, only when the connection state flips."""
        if self._last_reported_connected == self._connected:
            return
        self._last_reported_connected = self._connected
        self.emit(
            {
                "event_type": "printer_status",
                "connected": self._connected,
                "timestamp": _now_iso(),
            }
        )

    def _mark_ok(self) -> None:
        if not self._connected:
            # Coming back after an outage: publish the slots again even if
            # nothing changed, FilaMan may have missed updates meanwhile.
            self._need_emit = True
        self._connected = True
        self._last_error = None
        self._last_success_at = _now_iso()

    def _mark_failed(self, message: str) -> None:
        self._connected = False
        self._last_error = self._sanitize(message)

    async def _fetch_state(self) -> None:
        """Read /plugin/filaman/state and update caches. Caller holds the lock."""
        try:
            state = await self._request("GET", STATE_PATH)
            tools = self._parse_tools(state)
        except OctoPrintError as exc:
            self._mark_failed(str(exc))
            self._emit_connection()
            raise

        self._filaman_connected = (
            state.get("connected") if isinstance(state.get("connected"), bool) else None
        )
        err = state.get("error")
        self._filaman_error = self._sanitize(str(err)) if err else None

        if state.get("configured") is False:
            # Installed but not linked to FilaMan: tool data is meaningless
            # (nothing can be selected), so do not publish it.
            self._mark_failed(NOT_CONFIGURED_MESSAGE)
            self._emit_connection()
            raise OctoPrintError(NOT_CONFIGURED_MESSAGE)

        self._mark_ok()
        self._emit_connection()
        self._apply_tools(tools)

    async def refresh_status(self) -> dict[str, Any]:
        async with self._lock:
            await self._fetch_state()
        return {
            "connected": self._connected,
            "tools": {str(k): v for k, v in sorted(self._tools.items())},
            "last_error": self._last_error,
            "last_success_at": self._last_success_at,
        }

    # ----------------------------------------------------------- actions

    def _tool_from_ids(self, ams_id: Any, tray_id: Any) -> int:
        for value in (ams_id, tray_id):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("ams_id and tray_id must be integers")
        if ams_id != 0:
            raise ValueError(f"Unknown slot '{ams_id}-{tray_id}': tools use ams_id 0")
        if tray_id < 0:
            raise ValueError(f"Unknown slot '{ams_id}-{tray_id}'")
        return tray_id

    async def _set_tool_spool(self, tool: int, spool_id: int | None) -> None:
        async with self._lock:
            if tool not in self._tools:
                # Cache may be empty (never connected) or stale: look again.
                with contextlib.suppress(OctoPrintError):
                    await self._fetch_state()
            if tool not in self._tools:
                raise ValueError(f"Unknown slot '0-{tool}': OctoPrint has no tool {tool}")
            payload = await self._request(
                "POST",
                TOOL_SPOOL_PATH.format(tool=tool),
                {"spool_id": spool_id},
            )
            if isinstance(payload.get("tools"), list):
                # The plugin answers with its state; use it as is.
                self._mark_ok()
                self._apply_tools(self._parse_tools(payload))
            else:
                await self._fetch_state()

    async def send_filament_to_tray(
        self,
        ams_id: int,
        tray_id: int,
        filament_data: dict | None = None,
        spool_id: int | None = None,
        **_ignored: Any,
    ) -> None:
        """Select ``spool_id`` for OctoPrint tool ``tray_id`` (``ams_id`` is 0).

        Only sets OctoPrint's tool selection. Moving the spool to a FilaMan
        location is done by the OctoPrint plugin, not here.
        """
        if spool_id is None and isinstance(filament_data, dict):
            spool_id = filament_data.get("id")
        if isinstance(spool_id, bool) or not isinstance(spool_id, int) or spool_id <= 0:
            raise ValueError(
                "spool_id must be a positive integer (use clear_tray to unassign)"
            )
        tool = self._tool_from_ids(ams_id, tray_id)
        await self._set_tool_spool(tool, spool_id)

    async def clear_tray(self, ams_id: int, tray_id: int, **_ignored: Any) -> None:
        """Remove the spool from OctoPrint tool ``tray_id`` (``ams_id`` is 0)."""
        tool = self._tool_from_ids(ams_id, tray_id)
        await self._set_tool_spool(tool, None)

    # --------------------------------------------------------- lifecycle

    async def start(self) -> None:
        self.validate_config()
        self._running = True
        self._need_emit = True
        self._last_signature = None
        self._last_reported_connected = None
        try:
            async with self._lock:
                await self._fetch_state()
        except OctoPrintError as exc:
            logger.warning(
                "OctoPrint FilaMan printer %s: first poll failed: %s",
                self.printer_id,
                exc,
            )
        self._poll_task = asyncio.create_task(self._poll_loop())
        logger.info(
            "OctoPrint FilaMan driver started for printer %s (%s)",
            self.printer_id,
            self._url,
        )

    async def stop(self) -> None:
        self._running = False
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poll_task
        self._poll_task = None
        self._connected = False

    async def reconnect(self) -> None:
        await self.stop()
        await self.start()

    async def _poll_loop(self) -> None:
        last_logged: str | None = None
        while self._running:
            await asyncio.sleep(self._poll_interval)
            if not self._running:
                break
            try:
                async with self._lock:
                    await self._fetch_state()
                last_logged = None
            except OctoPrintError as exc:
                # Log a persistent problem once, not on every poll.
                if str(exc) != last_logged:
                    logger.warning(
                        "OctoPrint FilaMan printer %s: %s", self.printer_id, exc
                    )
                    last_logged = str(exc)
            except Exception as exc:  # noqa: BLE001 - keep the loop alive
                self._mark_failed(f"Unexpected error: {exc}")
                logger.exception(
                    "OctoPrint FilaMan printer %s: unexpected poll error",
                    self.printer_id,
                )

    # ------------------------------------------------------------ status

    async def get_display_state(self) -> dict[str, Any] | None:
        """Cached values only; called on every Display API poll."""
        return {"connected": self._connected}

    def health(self) -> dict[str, Any]:
        return {
            "driver_key": self.driver_key,
            "printer_id": self.printer_id,
            "running": self._running,
            "connected": self._connected,
            "octoprint_url": self._url,
            "filaman_connected": self._filaman_connected,
            "filaman_error": self._filaman_error,
            "last_error": self._last_error,
            "last_success_at": self._last_success_at,
            "slot_count": len(self._tools),
            "slots": self._build_slots(),
            "ams_info": self._build_ams_info(),
        }
