"""Tests for switch entity update flow."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from custom_components.ave_dominaplus import ws_commands
from custom_components.ave_dominaplus.const import (
    AVE_FAMILY_ONOFFLIGHTS,
    AVE_FAMILY_SCENARIO,
)
from custom_components.ave_dominaplus.switch import (
    AveSwitch,
    async_setup_entry,
    set_sensor_uid,
    update_switch,
)
from custom_components.ave_dominaplus.web_server import AveWebServer
from custom_components.ave_dominaplus.ws_connection_flow import on_connect_actions
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er


def _new_server(hass: HomeAssistant, **overrides) -> AveWebServer:
    """Build a webserver with defaults suitable for switch tests."""
    settings: dict[str, object] = {
        "ip_address": "192.168.1.10",
        "get_entities_names": True,
        "fetch_sensor_areas": True,
        "fetch_sensors": True,
        "fetch_lights": True,
        "fetch_covers": True,
        "fetch_thermostats": True,
        "on_off_lights_as_switch": True,
    }
    settings.update(overrides)
    server = AveWebServer(settings, hass, object())
    server.mac_address = "aa:bb:cc:dd:ee:ff"
    server.async_add_sw_entities = Mock()
    server.register_availability_entity = Mock()
    server.unregister_availability_entity = Mock()
    return server


def test_update_switch_creates_entity_for_onoff_family(hass: HomeAssistant) -> None:
    """A new switch should be created for ON/OFF light family updates."""
    server = _new_server(hass)

    update_switch(
        server,
        AVE_FAMILY_ONOFFLIGHTS,
        ave_device_id=5,
        device_status=1,
        name="Kitchen",
        address_dec=22,
    )

    unique_id = set_sensor_uid(server, AVE_FAMILY_ONOFFLIGHTS, 5)
    assert unique_id in server.switches
    server.async_add_sw_entities.assert_called_once()
    created = server.switches[unique_id]
    assert created.name is None
    assert created._ave_name == "Kitchen"
    assert created._attr_device_info.get("name") == "Kitchen"


def test_update_switch_skips_unsupported_family(hass: HomeAssistant) -> None:
    """Unsupported families should be ignored by update_switch."""
    server = _new_server(hass)

    update_switch(server, AVE_FAMILY_SCENARIO, 7, 1, name="Scenario")

    assert server.switches == {}
    server.async_add_sw_entities.assert_not_called()


def test_update_switch_skips_when_lights_feature_disabled(hass: HomeAssistant) -> None:
    """ON/OFF switch updates are ignored when fetch_lights is disabled."""
    server = _new_server(hass, fetch_lights=False)

    update_switch(server, AVE_FAMILY_ONOFFLIGHTS, 5, 1)

    assert server.switches == {}
    server.async_add_sw_entities.assert_not_called()


def test_update_switch_existing_respects_manual_rename(hass: HomeAssistant) -> None:
    """Existing switch updates should not overwrite HA user-renamed names."""
    server = _new_server(hass)
    unique_id = set_sensor_uid(server, AVE_FAMILY_ONOFFLIGHTS, 5)
    switch = AveSwitch(unique_id, AVE_FAMILY_ONOFFLIGHTS, 5, 0, server)
    switch.update_state = Mock()
    switch.set_name = Mock()
    switch.set_ave_name = Mock()
    switch.set_address_dec = Mock()
    server.switches[unique_id] = switch

    update_switch(server, AVE_FAMILY_ONOFFLIGHTS, 5, 1, name="AVE", address_dec=9)

    switch.update_state.assert_called_once_with(1)
    switch.set_ave_name.assert_called_once_with("AVE")
    switch.set_name.assert_not_called()
    switch.set_address_dec.assert_called_once_with(9)


def test_update_switch_existing_updates_name_when_allowed(hass: HomeAssistant) -> None:
    """Existing switch updates should apply AVE name when no user override exists."""
    server = _new_server(hass)
    unique_id = set_sensor_uid(server, AVE_FAMILY_ONOFFLIGHTS, 5)
    switch = AveSwitch(unique_id, AVE_FAMILY_ONOFFLIGHTS, 5, 0, server)
    switch.set_name = Mock()
    switch.set_ave_name = Mock()
    server.switches[unique_id] = switch

    update_switch(server, AVE_FAMILY_ONOFFLIGHTS, 5, 1, name="AVE")

    switch.set_ave_name.assert_called_once_with("AVE")
    switch.set_name.assert_not_called()


async def test_switch_commands_route_to_webserver(hass: HomeAssistant) -> None:
    """Switch command methods should route to webserver command APIs."""
    server = _new_server(hass)
    switch = AveSwitch("uid", AVE_FAMILY_ONOFFLIGHTS, 11, 0, server)

    with (
        patch.object(ws_commands, "switch_turn_on", new=AsyncMock()) as switch_turn_on,
        patch.object(
            ws_commands, "switch_turn_off", new=AsyncMock()
        ) as switch_turn_off,
        patch.object(ws_commands, "switch_toggle", new=AsyncMock()) as switch_toggle,
    ):
        await switch.async_turn_on()
        await switch.async_turn_off()
        await switch.async_toggle()

    switch_turn_on.assert_awaited_once_with(server, 11)
    switch_turn_off.assert_awaited_once_with(server, 11)
    switch_toggle.assert_awaited_once_with(server, 11)


async def test_switch_lifecycle_registers_and_unregisters_availability(
    hass: HomeAssistant,
) -> None:
    """Lifecycle hooks should register and unregister availability listeners."""
    server = _new_server(hass)
    switch = AveSwitch("uid", AVE_FAMILY_ONOFFLIGHTS, 11, 0, server)
    switch.async_write_ha_state = Mock()
    switch._pending_state_write = True

    with (
        patch(
            "homeassistant.helpers.entity.Entity.async_added_to_hass",
            new=AsyncMock(),
        ),
        patch(
            "homeassistant.helpers.entity.Entity.async_will_remove_from_hass",
            new=AsyncMock(),
        ),
    ):
        await switch.async_added_to_hass()
        await switch.async_will_remove_from_hass()

    server.register_availability_entity.assert_called_once_with(switch)
    server.unregister_availability_entity.assert_called_once_with(switch)
    switch.async_write_ha_state.assert_called_once()


def test_switch_build_name_covers_scenario_family(hass: HomeAssistant) -> None:
    """Scenario family should get a scenario-oriented default name."""
    server = _new_server(hass)
    switch = AveSwitch("uid", AVE_FAMILY_SCENARIO, 33, 0, server)

    assert switch.name is None
    assert switch._attr_device_info.get("translation_key") == "scenario"
    assert switch._attr_device_info.get("translation_placeholders") == {"id": "33"}


def test_switch_set_ave_name_updates_device_info_name(hass: HomeAssistant) -> None:
    """AVE name updates should refresh switch endpoint device_info display name."""
    server = _new_server(hass)
    switch = AveSwitch(
        "uid",
        AVE_FAMILY_ONOFFLIGHTS,
        12,
        0,
        server,
        ave_name=None,
    )
    switch.entity_id = "switch.uid"
    switch.async_write_ha_state = Mock()

    assert switch._attr_device_info.get("name") is None
    assert switch._attr_device_info.get("translation_key") == "light"

    switch.set_ave_name("Kitchen")

    assert switch._attr_device_info.get("name") == "Kitchen"


@pytest.mark.parametrize("lights", [True, False])
async def test_managed_plug_discovery_and_control(
    hass: HomeAssistant, *, lights: bool
) -> None:
    """Discover an outlet independently of light settings and follow server state."""
    server = _new_server(hass, fetch_lights=lights, on_off_lights_as_switch=False)
    server.async_add_sw_entities = None
    add = Mock()
    entry = SimpleNamespace(runtime_data=server, entry_id="test")
    await async_setup_entry(hass, entry, add)
    server.ws_conn = SimpleNamespace(closed=False)
    server.send_ws_command = AsyncMock()
    server.update_light = Mock()

    await server.manage_incoming_messages("li2", [], [["42", "Desk", "9", "31"]])
    plug = server.switches["ave_switch_9_42"]
    add.assert_called_once_with([plug])
    assert plug.device_class is SwitchDeviceClass.OUTLET
    assert plug.device_info["name"] == "Desk"
    assert plug.extra_state_attributes["AVE address_hex"] == "1F"
    assert plug.is_on is None

    await server.manage_incoming_messages("gsf", ["9"], [["42", "0"]])
    assert plug.is_on is False
    await plug.async_turn_on()
    assert plug.is_on is False
    await server.manage_incoming_messages("upd", ["WS", "9", "42", "1"], [])
    assert plug.is_on is True
    await plug.async_turn_off()
    await server.manage_incoming_messages("upd", ["WS", "9", "42", "0"], [])
    assert plug.is_on is False
    await plug.async_toggle()
    assert server.send_ws_command.await_args_list == [
        call("EBI", ["42", "11"]),
        call("EBI", ["42", "12"]),
        call("EBI", ["42", "10"]),
    ]
    add.assert_called_once()
    server.update_light.assert_not_called()


@pytest.mark.parametrize(
    ("enabled", "present"), [(True, True), (False, True), (True, False)]
)
async def test_managed_plug_bootstrap(
    hass: HomeAssistant, *, enabled: bool, present: bool
) -> None:
    """Only request plug updates for discovered, enabled outlets on each connection."""
    server = _new_server(
        hass,
        fetch_managed_plugs=enabled,
        fetch_lights=False,
        fetch_thermostats=False,
        get_entities_names=False,
    )
    server.ws_conn = SimpleNamespace(closed=False)
    server.update_switch = update_switch

    async def reply(command, *_args):
        if command == "LI2":
            records = [["42", "Desk", "9", "31"]] if present else []
            await server.manage_incoming_messages("li2", [], records)

    server.send_ws_command = AsyncMock(side_effect=reply)
    for _ in range(2):
        await on_connect_actions(server)
        calls = server.send_ws_command.await_args_list
        assert (call("GSF", ["9"]) in calls) == (enabled and present)
        assert (call("WSF", ["9"]) in calls) == (enabled and present)
        server.send_ws_command.reset_mock()

    await server.manage_incoming_messages("gsf", ["9"], [["42", "1"]])
    await server.manage_incoming_messages("upd", ["WS", "9", "99", "1"], [])
    if enabled and present:
        server.async_add_sw_entities.assert_called_once()
        plug = server.switches["ave_switch_9_42"]
        assert plug.is_on is True
        assert plug.device_info["translation_key"] == "managed_plug"
        assert plug.device_info["translation_placeholders"] == {"id": "42"}
    else:
        assert not server.switches


async def test_eight_outlets(hass: HomeAssistant, mock_config_entry) -> None:
    """An eight-plug installation should keep distinct outlets across a reload."""
    mock_config_entry.add_to_hass(hass)
    with (
        patch.object(AveWebServer, "authenticate", return_value=True),
        patch.object(AveWebServer, "start", new=AsyncMock()),
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        entity_sets = []
        for reload_entry in (False, True):
            if reload_entry:
                assert await hass.config_entries.async_reload(
                    mock_config_entry.entry_id
                )
                await hass.async_block_till_done()
            server = mock_config_entry.runtime_data
            server._set_connected(True)
            records = [[str(i), f"Outlet {i}", "9", str(i + 10)] for i in range(30, 38)]
            await server.manage_incoming_messages("li2", [], records)
            await server.manage_incoming_messages(
                "gsf", ["9"], [[r[0], "0"] for r in records]
            )
            await hass.async_block_till_done()
            outlets = hass.states.async_all("switch")
            assert len(outlets) == 8
            assert all(
                s.state == "off" and s.attributes["device_class"] == "outlet"
                for s in outlets
            )
            assert (
                len(
                    {
                        er.async_get(hass).async_get(s.entity_id).device_id
                        for s in outlets
                    }
                )
                == 8
            )
            entity_sets.append({s.entity_id for s in outlets})
            await server.manage_incoming_messages("upd", ["WS", "9", "32", "1"], [])
            await hass.async_block_till_done()
            assert [
                s.attributes["AVE_device_id"]
                for s in hass.states.async_all("switch")
                if s.state == "on"
            ] == [32]
        assert entity_sets[0] == entity_sets[1]
        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
