"""Power discovery through the AVE WebSocket and real HA entity registry."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from custom_components.ave_dominaplus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ave_dominaplus.light import update_light
from custom_components.ave_dominaplus.sensor import update_power
from custom_components.ave_dominaplus.switch import update_switch
from custom_components.ave_dominaplus.web_server import AveWebServer
from custom_components.ave_dominaplus.ws_connection_flow import on_connect_actions
from homeassistant.helpers import entity_registry as er

from .web_server_harness import FakeWSConnection, make_server

DEVICES = [
    ["12", "Desk", "1", "18"],
    ["13", "Dining", "2", "19"],
    ["14", "Outlet", "9", "20"],
    ["15", "Unmetered", "9", "21"],
]


@pytest.mark.parametrize("as_switch", [True, False])
async def test_power_discovery_and_reload(hass, mock_config_entry, *, as_switch: bool):
    """Attach sensors to the correct controls, independently of thermostat support."""
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            "on_off_lights_as_switch": as_switch,
            "fetch_thermostats": as_switch,
        },
    )
    registry = er.async_get(hass)
    with (
        patch.object(AveWebServer, "authenticate", return_value=True),
        patch.object(AveWebServer, "start", new=AsyncMock()),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        previous = {}
        for reload_entry in (False, True):
            if reload_entry:
                assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
            server = entry.runtime_data
            server._set_connected(True)
            await server.manage_incoming_messages("li2", [], DEVICES)
            assert not server.power_sensors
            assert not server.numbers
            # Consecutive frames may arrive before the first sensor is attached.
            await server.on_message(
                b"\x02pwr\x1d12\x1d0\x0300\x04\x02pwr\x1d13\x1d17\x0300\x04"
                b"\x02pwr\x1d14\x1d101\x0300\x04\x02pwr\x1d14\x1d120\x0300\x04"
            )
            await hass.async_block_till_done()
            assert len(server.power_sensors) == 3
            current = {}
            for key, value in [((1, 12), "0"), ((2, 13), "17"), ((9, 14), "120")]:
                sensor = server.power_sensors[key]
                source = server.power_sources[key[1]]
                state = hass.states.get(sensor.entity_id)
                assert state.state == value
                assert state.attributes["unit_of_measurement"] == "W"
                assert state.attributes["device_class"] == "power"
                assert state.attributes["state_class"] == "measurement"
                assert (
                    registry.async_get(sensor.entity_id).device_id
                    == registry.async_get(source.entity_id).device_id
                )
                current[key] = sensor.entity_id
            if previous:
                assert current == previous
            previous = current
            assert len(hass.states.async_all("sensor")) == 3

            await server.manage_incoming_messages("pwr", ["14", "0"], [])
            assert hass.states.get(current[9, 14]).state == "0"
            diagnostics = await async_get_config_entry_diagnostics(hass, entry)
            runtime = diagnostics["runtime"]
            assert runtime["entity_counts"]["power_sensors"] == 3
            assert runtime["entity_counts"]["sensors"] == 3
            assert runtime["power"] == {
                "eligible_devices": 4,
                "messages_received": 5,
                "invalid_messages": 0,
                "unmatched_messages": 0,
                "devices": [
                    {
                        "device_id": 12,
                        "device_type": 1,
                        "reports": 1,
                        "latest_watts": 0,
                    },
                    {
                        "device_id": 13,
                        "device_type": 2,
                        "reports": 1,
                        "latest_watts": 17,
                    },
                    {
                        "device_id": 14,
                        "device_type": 9,
                        "reports": 3,
                        "latest_watts": 0,
                    },
                ],
            }
            server._set_connected(False)
            assert hass.states.get(current[2, 13]).state == "unavailable"
            server._set_connected(True)
            await server.manage_incoming_messages("li2", [], DEVICES)
            assert hass.states.get(current[2, 13]).state == "unavailable"
            await server.manage_incoming_messages("pwr", ["13", "20"], [])
            assert hass.states.get(current[2, 13]).state == "20"
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("lights", "plugs"), [(False, True), (True, False), (False, False)]
)
async def test_power_filters_and_startup(hass, *, lights: bool, plugs: bool):
    """Request cached watts before live updates only when eligible endpoints exist."""
    server = make_server(
        hass,
        fetch_lights=lights,
        fetch_managed_plugs=plugs,
        fetch_thermostats=False,
        get_entities_names=False,
    )
    server.ws_conn = FakeWSConnection()
    server.update_power = update_power
    server.update_light = update_light
    server.update_switch = update_switch
    server.async_add_sw_entities = Mock()
    server.async_add_lg_entities = Mock()
    server.async_add_number_entities = Mock()

    async def reply(command, *_args):
        if command == "LI2":
            await server.manage_incoming_messages(
                "li2", [], [*DEVICES, ["19", "$RGB", "1", "22"]]
            )

    server.send_ws_command = AsyncMock(side_effect=reply)
    await on_connect_actions(server)
    calls = server.send_ws_command.await_args_list
    if lights or plugs:
        assert calls[-2:] == [call("SU2"), call("SU3")]
    else:
        assert call("SU2") not in calls
    for device_id in ("12", "13", "14", "19", "999"):
        await server.manage_incoming_messages("pwr", [device_id, "40"], [])
    expected = {(1, 12), (2, 13)} if lights else set()
    if plugs:
        expected.add((9, 14))
    assert set(server.power_sensors) == expected
    assert server.power_unmatched == 5 - len(expected)
    assert server.async_add_number_entities.call_count == len(expected)


async def test_bad_power_frames_do_not_disrupt_discovery(hass):
    """Reject malformed reports and stale IDs without corrupting valid readings."""
    server = make_server(hass)
    server.update_switch = update_switch
    server.update_power = update_power
    server.async_add_sw_entities = Mock()
    server.async_add_number_entities = Mock()
    await server.manage_incoming_messages("li2", [], DEVICES[2:])
    for params in (
        [],
        ["14"],
        ["x", "2"],
        ["14", "-1"],
        ["14", "nan"],
        ["14", "3", "4"],
    ):
        await server.manage_incoming_messages("pwr", params, [])
    assert server.power_invalid == 6
    assert not server.power_sensors
    await server.manage_incoming_messages("pwr", ["14", "30"], [])
    await server.manage_incoming_messages("li2", [], [])
    await server.manage_incoming_messages("pwr", ["14", "10"], [])
    assert server.power_unmatched == 1
    assert server.power_messages == 8
    assert server.power_sensors[9, 14].native_value == 30
