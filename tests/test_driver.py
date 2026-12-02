"""Driver tests against a fake OctoPrint (no real network, localhost only)."""

import json
import logging

import pytest

from octoprint_filaman.driver import (
    NOT_CONFIGURED_MESSAGE,
    NOT_INSTALLED_MESSAGE,
    Driver,
    OctoPrintError,
)

from .conftest import API_KEY


def slot_events(events):
    return [e for e in events if e["event_type"] == "slots_update"]


def slots_by_index(event):
    return {s["slot_index"]: s for s in event["slots"]}


async def test_single_tool_without_spool(octoprint, make_driver):
    driver, events = make_driver()
    await driver.refresh_status()
    updates = slot_events(events)
    assert len(updates) == 1
    slot = slots_by_index(updates[0])["0-0"]
    assert slot["slot_name"] == "Tool 0"
    assert slot["slot_kind"] == "toolhead"
    assert slot["present"] is False
    assert slot["spool_id"] is None
    assert updates[0]["ams_info"]["ams_units"] == []
    assert driver.health()["connected"] is True


async def test_three_tools_with_spools(octoprint, make_driver):
    octoprint.spools = {0: 12, 1: None, 2: 7}
    driver, events = make_driver()
    await driver.refresh_status()
    slots = slots_by_index(slot_events(events)[0])
    assert set(slots) == {"0-0", "0-1", "0-2"}
    assert (slots["0-0"]["spool_id"], slots["0-0"]["present"]) == (12, True)
    assert (slots["0-1"]["spool_id"], slots["0-1"]["present"]) == (None, False)
    assert (slots["0-2"]["spool_id"], slots["0-2"]["present"]) == (7, True)
    assert slots["0-2"]["slot_name"] == "Tool 2"


async def test_no_reemit_without_change(octoprint, make_driver):
    octoprint.spools = {0: 5}
    driver, events = make_driver()
    await driver.refresh_status()
    await driver.refresh_status()
    await driver.refresh_status()
    assert len(slot_events(events)) == 1
    octoprint.spools[0] = 6
    await driver.refresh_status()
    assert len(slot_events(events)) == 2
    assert slots_by_index(slot_events(events)[1])["0-0"]["spool_id"] == 6


async def test_tool_count_changes(octoprint, make_driver):
    octoprint.spools = {0: 1}
    driver, events = make_driver()
    await driver.refresh_status()
    octoprint.spools = {0: 1, 1: 2, 2: None}
    await driver.refresh_status()
    grown = slots_by_index(slot_events(events)[-1])
    assert set(grown) == {"0-0", "0-1", "0-2"}
    assert all(s.get("is_active", True) for s in grown.values())

    octoprint.spools = {0: 1}
    await driver.refresh_status()
    shrunk = slots_by_index(slot_events(events)[-1])
    assert shrunk["0-0"].get("is_active", True) is True
    for gone in ("0-1", "0-2"):
        assert shrunk[gone]["is_active"] is False
        assert shrunk[gone]["present"] is False
        assert shrunk[gone]["spool_id"] is None
    # Retired tools stay in the next snapshot unchanged: no extra emit.
    count = len(slot_events(events))
    await driver.refresh_status()
    assert len(slot_events(events)) == count
    # A tool that comes back is active again.
    octoprint.spools = {0: 1, 1: 9}
    await driver.refresh_status()
    back = slots_by_index(slot_events(events)[-1])
    assert back["0-1"].get("is_active", True) is True and back["0-1"]["spool_id"] == 9
    assert back["0-2"]["is_active"] is False


async def test_send_filament_to_tray_posts_tool_and_body(octoprint, make_driver):
    octoprint.spools = {0: None, 1: None}
    driver, events = make_driver()
    await driver.refresh_status()
    # Exactly what the frontend sends, plus an unknown extra kwarg.
    await driver.send_filament_to_tray(
        ams_id=0, tray_id=1, filament_data={"material_type": "PLA"}, spool_id=17, foo=1
    )
    posts = [r for r in octoprint.requests if r[0] == "POST"]
    assert posts == [("POST", "/plugin/filaman/tools/1/spool", API_KEY, {"spool_id": 17})]
    assert octoprint.spools[1] == 17
    last = slots_by_index(slot_events(events)[-1])
    assert last["0-1"]["spool_id"] == 17 and last["0-1"]["present"] is True
    assert last["0-0"]["spool_id"] is None


async def test_send_filament_spool_id_from_filament_data(octoprint, make_driver):
    driver, _ = make_driver()
    await driver.send_filament_to_tray(0, 0, {"id": 3})
    assert octoprint.spools[0] == 3


async def test_send_filament_validation(octoprint, make_driver):
    driver, _ = make_driver()
    await driver.refresh_status()
    with pytest.raises(ValueError):
        await driver.send_filament_to_tray(0, 0, {}, spool_id=None)
    with pytest.raises(ValueError):
        await driver.send_filament_to_tray(1, 0, {}, spool_id=5)
    with pytest.raises(ValueError):
        await driver.send_filament_to_tray(0, 4, {}, spool_id=5)
    with pytest.raises(ValueError):
        await driver.send_filament_to_tray(0, "0", {}, spool_id=5)
    assert not [r for r in octoprint.requests if r[0] == "POST"]


async def test_clear_tray_unassigns(octoprint, make_driver):
    octoprint.spools = {0: 8}
    driver, events = make_driver()
    await driver.refresh_status()
    await driver.clear_tray(ams_id=0, tray_id=0)
    posts = [r for r in octoprint.requests if r[0] == "POST"]
    assert posts[-1][3] == {"spool_id": None}
    last = slots_by_index(slot_events(events)[-1])
    assert last["0-0"]["spool_id"] is None and last["0-0"]["present"] is False


async def test_post_error_message_from_plugin(octoprint, make_driver):
    driver, _ = make_driver()
    with pytest.raises(OctoPrintError, match="Spool 404 not found"):
        await driver.send_filament_to_tray(0, 0, {}, spool_id=404)
    octoprint.post_status = 502
    with pytest.raises(OctoPrintError, match="FilaMan not reachable"):
        await driver.send_filament_to_tray(0, 0, {}, spool_id=1)


async def test_404_means_plugin_not_installed(octoprint, make_driver):
    octoprint.installed = False
    driver, events = make_driver()
    with pytest.raises(OctoPrintError):
        await driver.refresh_status()
    health = driver.health()
    assert health["connected"] is False
    assert health["last_error"] == NOT_INSTALLED_MESSAGE
    assert health["last_success_at"] is None
    assert not slot_events(events)


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_errors(octoprint, make_driver, status):
    octoprint.auth_status = status
    driver, _ = make_driver()
    with pytest.raises(OctoPrintError):
        await driver.refresh_status()
    health = driver.health()
    assert health["connected"] is False
    assert str(status) in health["last_error"]
    assert API_KEY not in json.dumps(health)


async def test_not_configured_surfaces_in_health(octoprint, make_driver):
    octoprint.configured = False
    driver, events = make_driver()
    with pytest.raises(OctoPrintError):
        await driver.refresh_status()
    health = driver.health()
    assert health["connected"] is False
    assert health["last_error"] == NOT_CONFIGURED_MESSAGE
    assert not slot_events(events)


async def test_filaman_link_down_is_reported_but_slots_stay(octoprint, make_driver):
    octoprint.spools = {0: 4}
    octoprint.filaman_connected = False
    octoprint.filaman_error = "FilaMan unreachable"
    driver, events = make_driver()
    await driver.refresh_status()
    health = driver.health()
    assert health["connected"] is True
    assert health["filaman_connected"] is False
    assert health["filaman_error"] == "FilaMan unreachable"
    assert slot_events(events)


async def test_unreachable(make_driver):
    driver, _ = make_driver(octoprint_url="http://127.0.0.1:9", request_timeout_seconds=2)
    with pytest.raises(OctoPrintError, match="not reachable"):
        await driver.refresh_status()
    assert driver.health()["connected"] is False


async def test_reconnect_emits_slots_again(octoprint, make_driver):
    octoprint.spools = {0: 2}
    driver, events = make_driver()
    await driver.refresh_status()
    octoprint.auth_status = 403
    with pytest.raises(OctoPrintError):
        await driver.refresh_status()
    octoprint.auth_status = None
    before = len(slot_events(events))
    await driver.refresh_status()
    assert len(slot_events(events)) == before + 1
    statuses = [e["connected"] for e in events if e["event_type"] == "printer_status"]
    assert statuses == [True, False, True]


async def test_api_key_not_in_logs_or_health(octoprint, make_driver, caplog):
    caplog.set_level(logging.DEBUG)
    octoprint.auth_status = 401
    driver, _ = make_driver()
    driver.enable_debug_log()
    await driver.start()
    await driver.stop()
    dumped = json.dumps(driver.health()) + caplog.text + json.dumps(driver.get_debug_log())
    assert API_KEY not in dumped
    assert driver.health()["last_error"]


async def test_start_stop_polls_and_emits(octoprint, make_driver):
    octoprint.spools = {0: 3}
    driver, events = make_driver()
    await driver.start()
    assert len(slot_events(events)) == 1
    assert driver.health()["running"] is True
    await driver.stop()
    assert driver.health()["running"] is False
    assert driver.health()["connected"] is False


async def test_start_with_failure_does_not_raise(octoprint, make_driver):
    octoprint.installed = False
    driver, _ = make_driver()
    await driver.start()
    assert driver.health()["last_error"] == NOT_INSTALLED_MESSAGE
    await driver.stop()


async def test_get_display_state(octoprint, make_driver):
    driver, _ = make_driver()
    await driver.refresh_status()
    assert await driver.get_display_state() == {"connected": True}


def test_validate_config():
    ok = Driver(1, {"octoprint_url": "http://octopi.local"}, lambda e: None)
    ok.validate_config()
    for url in ("", "octopi.local", "ftp://x", "http://user:pw@host"):
        with pytest.raises(ValueError):
            Driver(1, {"octoprint_url": url}, lambda e: None).validate_config()


def test_config_clamping():
    d = Driver(
        1,
        {"octoprint_url": "http://x", "poll_interval_seconds": 1, "request_timeout_seconds": 999},
        lambda e: None,
    )
    assert d._poll_interval == 3 and d._request_timeout == 120
    d = Driver(1, {"octoprint_url": "http://x"}, lambda e: None)
    assert d._poll_interval == 10 and d._request_timeout == 10 and d._verify_tls is True


async def test_redirect_not_followed(octoprint, make_driver):
    from aiohttp import web

    # A server that redirects everything: must surface as an error, no follow.
    app = web.Application()

    async def redirect(request):
        raise web.HTTPFound("http://127.0.0.1:1/elsewhere")

    app.router.add_route("*", "/{tail:.*}", redirect)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        driver, _ = make_driver(octoprint_url=f"http://127.0.0.1:{port}")
        with pytest.raises(OctoPrintError, match="redirect"):
            await driver.refresh_status()
    finally:
        await runner.cleanup()
