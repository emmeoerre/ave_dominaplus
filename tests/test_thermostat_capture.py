"""Checks for the opt-in wall thermostat diagnostic action."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.ave_dominaplus import thermostat_capture as cap
from custom_components.ave_dominaplus.const import DOMAIN
from homeassistant.core import Context
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_registry as er

STATUS = b"wts\x1d42\x1e1\x1d0\x1d56\x1d0\x1d1\x1d283\x1d1\x1d195\x1d0\x1d0"
WALL = b"1009ff300ce300cdfb0b"
OTHER = b"400701014001"


def packet(hex_data):
    """Add the AVEbus checksum to a fixture."""
    body = bytes.fromhex(hex_data.decode())
    checksum = 65535 - sum(255 - byte for byte in body)
    return hex_data + f"{checksum:04x}".encode()


def test_filter_and_snapshots():
    """Only thermostat records with the correct family and address survive."""
    trace = cap._Trace(42, 48)
    data = (
        packet(OTHER) + WALL + packet(b"1009ff310c6300c3") + packet(b"1009ff30076300c3")
    )
    trace.parse(b"abm\x1d4\x1d" + data, 1.25)
    trace.parse(b"upd\x1dTP\x1d41\x1d123", 1.3)
    trace.parse(b"upd\x1dTP\x1d42\x1d205", 1.4)
    trace.parse(b"upd\x1dWT\x1dO\x1d42\x1d0", 1.5)
    assert trace.bus_frames == 4
    assert trace.events == [
        {
            "ms": 1250,
            "direction": "from_thermostat",
            "class": 2,
            "size": 10,
            "opcode": "E3",
            "value": 205,
        },
        {"ms": 1400, "update": "TP", "value": 205},
        {"ms": 1500, "update": "WT O", "value": 0},
    ]
    assert trace.parse(STATUS.replace(b"42", b"43"), 2) is None
    assert trace.parse(STATUS, 2) == {
        "responding": 1,
        "configuration": 56,
        "offset_tenths": 0,
        "ambient_tenths": 283,
        "target_tenths": 195,
        "local_off": 0,
    }


@pytest.mark.parametrize(
    "data", [b"bad", b"xx", b"", WALL[:-2] + b"11", WALL + b"00", WALL + WALL]
)
def test_bad_batch(data):
    """Reject truncated, corrupt or inconsistent batches as a whole."""
    trace = cap._Trace(42, 48)
    trace.parse(b"abm\x1d1\x1d" + data, 0)
    assert trace.invalid == 1
    assert not trace.events and not trace.bus_frames


def test_bounded_report():
    """The response size is independent of unrelated traffic volume."""
    trace = cap._Trace(42, 48)
    for i in range(cap.MAX_EVENTS + 3):
        trace.parse(b"abm\x1d1\x1d" + packet(b"10093001c06300c3"), i)
    assert len(trace.events) == cap.MAX_EVENTS
    assert trace.events[0]["direction"] == "to_thermostat"
    assert trace.omitted == 3


async def test_read_only_window(monkeypatch):
    """Stop forwarding, read the final value and return only curated data."""
    monkeypatch.setattr(cap, "WINDOW", 0.05)
    ws = AsyncMock()
    responses = asyncio.Queue()
    status = cap._frame(STATUS)
    sent = []

    async def send(data):
        sent.append(data)
        if data == cap._frame(b"WTS\x1d42"):
            responses.put_nowait(status[:5])
            responses.put_nowait(status[5:])
        elif data == cap._frame(b"ABR\x1dSTM"):
            responses.put_nowait(
                b"bad block\x04"
                + cap._frame(b"ping")
                + cap._frame(b"abm\x1d1\x1d" + WALL)
            )

    async def receive():
        return SimpleNamespace(
            type=aiohttp.WSMsgType.BINARY, data=await responses.get()
        )

    ws.send_bytes.side_effect = send
    ws.receive.side_effect = receive
    result = await cap._listen(ws, cap._Trace(42, 48))
    assert result["invalid_messages"] == 1
    assert result["events"][0]["opcode"] == "E3"
    assert result["before"] == result["after"]
    assert sent == [
        cap._frame(m)
        for m in (
            b"WTS\x1d42",
            b"SU3",
            b"ABR\x1dSTM",
            b"PONG",
            b"ABR\x1dSPM",
            b"WTS\x1d42",
        )
    ]


@pytest.fixture
def thermostat(hass, mock_config_entry):
    """Register an entity and a connected AVE entry."""
    mock_config_entry.add_to_hass(hass)
    entity = er.async_get(hass).async_get_or_create(
        "climate", DOMAIN, "test_42", config_entry=mock_config_entry
    )
    server = SimpleNamespace(
        thermostats={
            entity.unique_id: SimpleNamespace(
                family=4, ave_properties=SimpleNamespace(device_id=42)
            )
        },
        all_thermostats_raw={42: {"address_dec": 48}},
        connected=True,
        settings=SimpleNamespace(host="fixture.local"),
    )
    mock_config_entry.runtime_data = server
    cap.async_register_capture(hass)

    async def invoke(**kwargs):
        return await hass.services.async_call(
            DOMAIN,
            cap.SERVICE,
            {"entity_id": entity.entity_id},
            blocking=True,
            return_response=True,
            **kwargs,
        )

    return server, invoke


async def test_service_guards(thermostat, hass):
    """Reject non-admin users, missing addresses and ambiguous addresses."""
    server, invoke = thermostat
    with (
        patch.object(
            hass.auth, "async_get_user", return_value=SimpleNamespace(is_admin=False)
        ),
        pytest.raises(Unauthorized),
    ):
        await invoke(context=Context(user_id="not_admin"))
    server.all_thermostats_raw[43] = {"address_dec": 48}
    with pytest.raises(ServiceValidationError, match="unique"):
        await invoke()
    server.all_thermostats_raw.clear()
    with pytest.raises(ServiceValidationError, match="unique"):
        await invoke()


async def test_action_cleanup(thermostat):
    """Prevent overlapping captures and release the socket on cancel or failure."""
    _, invoke = thermostat
    entered = asyncio.Event()

    async def wait_for_message():
        entered.set()
        await asyncio.Future()

    session = MagicMock()
    client = session.ws_connect.return_value
    ws = AsyncMock()
    client.__aenter__.return_value = ws
    ws.receive.side_effect = wait_for_message
    with patch.object(cap, "async_get_clientsession", return_value=session):
        task = asyncio.create_task(invoke())
        await asyncio.wait_for(entered.wait(), timeout=3)
        with pytest.raises(ServiceValidationError, match="already running"):
            await invoke()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        client.__aexit__.assert_awaited_once()
        ws.receive.side_effect = None
        ws.receive.return_value = SimpleNamespace(type=aiohttp.WSMsgType.CLOSED)
        with pytest.raises(HomeAssistantError, match="closed unexpectedly"):
            await invoke()
        assert client.__aexit__.await_count == 2


def test_class_9_control_includes_peer_and_payload_only():
    """Distinguish a regulation request from an unrelated frame at the same address."""
    trace = cap._Trace(42, 48)
    frames = (
        packet(b"48093030dc510003")
        + packet(b"48093130dcd10001")
        + packet(b"4809303070510003")
    )
    trace.parse(b"abm\x1d3\x1d" + frames, 1)
    assert trace.bus_frames == 3
    assert trace.events == [
        {
            "ms": 1000,
            "direction": "from_thermostat",
            "class": 9,
            "size": 10,
            "opcode": opcode,
            "peer_type": "D",
            "payload": payload,
        }
        for opcode, payload in (("51", "00 03"), ("D1", "00 01"))
    ]


@pytest.mark.parametrize(
    ("address", "selector"), [(0, 55), (0x31, 55), (0xFF, 98), (0x30, 0x63)]
)
def test_fixed_queries_only(address, selector):
    """Refuse other selectors and ambiguous destinations."""
    with pytest.raises(ValueError):
        cap._read_request(address, selector)


AMBIENT_REQUEST = cap._frame(b"ABM\x1dC0073001C037FBF4")
TARGET_REQUEST = cap._frame(b"ABM\x1dC0073001C062FC1F")
ECHO = b"c0073001c037fbf4"
REPLY = b"b80901300c2300dffa07"


@pytest.mark.parametrize(
    ("case", "outcome"),
    [
        ("ok", "sent_once"),
        ("silent", "skipped_no_ambient_reply"),
        ("no_echo", "skipped_no_ambient_reply"),
        ("reverse", "skipped_no_ambient_reply"),
        ("other_zone", "skipped_no_ambient_reply"),
        ("broadcast", "skipped_no_ambient_reply"),
        ("corrupt", "skipped_no_ambient_reply"),
        ("type_zero", "skipped_model_or_offline"),
        ("offline", "skipped_model_or_offline"),
        ("subordinate", "skipped_address"),
    ],
)
async def test_active_window(monkeypatch, case, outcome):
    """Use one control read and only then, on a positive control, one target query."""
    monkeypatch.setattr(cap, "WINDOW", 0.25)
    monkeypatch.setattr(cap, "CONTROL_AT", 0.01)
    monkeypatch.setattr(cap, "CONTROL_WAIT", 0.08)
    status = STATUS
    if case == "type_zero":
        status = STATUS.replace(b"56", b"48")
    if case == "offline":
        status = STATUS.replace(b"\x1e1", b"\x1e0")
    ws = AsyncMock()
    responses = asyncio.Queue()
    requests = []

    def abm(packet_hex):
        return cap._frame(b"abm\x1d1\x1d" + packet_hex)

    async def send(data):
        if data == cap._frame(b"WTS\x1d42"):
            responses.put_nowait(cap._frame(status))
        if data.startswith(b"\x02ABM"):
            requests.append(data)
        if data == AMBIENT_REQUEST:
            reply = {
                "ok": [ECHO, REPLY, REPLY],
                "silent": [ECHO],
                "no_echo": [REPLY],
                "reverse": [REPLY, ECHO],
                "other_zone": [ECHO, packet(b"b80901400c2300df")],
                "broadcast": [ECHO, packet(b"b809ff300c2300df")],
                "corrupt": [ECHO, REPLY[:-2] + b"11"],
            }[case]
            responses.put_nowait(b"".join(abm(p) for p in reply))
        if data == TARGET_REQUEST:
            responses.put_nowait(
                abm(b"c0073001c062fc1f") + abm(packet(b"100901300c6300d2"))
            )

    async def receive():
        return SimpleNamespace(
            type=aiohttp.WSMsgType.BINARY, data=await responses.get()
        )

    ws.send_bytes.side_effect = send
    ws.receive.side_effect = receive
    result = await cap._listen(
        ws, cap._Trace(42, 49 if case == "subordinate" else 48, experimental=True)
    )
    assert result["probe"]["status"] == outcome
    if outcome == "sent_once":
        assert requests == [AMBIENT_REQUEST, TARGET_REQUEST]
        assert "setpoint_echo_ms" in result["probe"]
        assert result["events"][-1]["value"] == 210
        assert result["before"] == result["after"]
    elif outcome == "skipped_no_ambient_reply":
        assert requests == [AMBIENT_REQUEST]
    else:
        assert not requests


async def test_default_is_passive(thermostat):
    """No opt-in can carry over from another service call."""
    _, invoke = thermostat
    with patch.object(
        cap, "_capture", new_callable=AsyncMock, return_value={}
    ) as capture:
        await invoke()
        assert capture.await_args.args[-1].experimental is False
