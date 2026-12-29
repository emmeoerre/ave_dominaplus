"""Short, opt-in thermostat trace for diagnosing physical setpoint changes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from functools import reduce
from operator import xor
from typing import TYPE_CHECKING, Any

import aiohttp
import voluptuous as vol

from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service

from .const import AVE_FAMILY_THERMOSTAT, DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .web_server import AveWebServer

SERVICE = "capture_thermostat"
WINDOW = 40
CONTROL_AT = 24
CONTROL_WAIT = 3
MAX_EVENTS = 64
_GS = b"\x1d"
_RS = b"\x1e"


def _frame(command: bytes) -> bytes:
    body = b"\x02" + command + b"\x03"
    return body + f"{reduce(xor, body, 255):02X}".encode() + b"\x04"


def _zone_master(address: int) -> bool:
    """Only direct zone masters. Do not query group or subordinate addresses."""
    return 0x10 <= address <= 0xE0 and address % 16 == 0


def _read_request(address: int, selector: int) -> bytes:
    """Build only the two fixed class-24 requests, with no value field."""
    if not _zone_master(address) or selector not in (0x37, 0x62):
        raise ValueError("Invalid thermostat query")
    packet = bytes((0xC0, 7, address, 1, 0xC0, selector))
    checksum = 65535 - sum(255 - byte for byte in packet)
    data = packet + checksum.to_bytes(2, "big")
    return _frame(b"ABM" + _GS + data.hex().upper().encode("ascii"))


def _batch(count: bytes, data: bytes) -> list[bytes]:
    """Validate the entire batch before attributing any frame to a device."""
    raw = bytes.fromhex(data.decode("ascii"))
    frames = []
    while raw:
        if len(raw) < 8:
            raise ValueError
        size = (raw[1] & 31) + 1
        if not 8 <= size <= len(raw):
            raise ValueError
        packet, raw = raw[:size], raw[size:]
        checksum = 65535 - sum(255 - byte for byte in packet[:-2])
        if checksum != int.from_bytes(packet[-2:], "big"):
            raise ValueError
        frames.append(packet)
    if not frames or len(frames) != int(count):
        raise ValueError
    return frames


@dataclass
class _Trace:
    """Keep only selected thermostat data. Never retain full bus messages."""

    device: int
    address: int
    experimental: bool = False
    probe: dict[str, int | str] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    bus_frames: int = 0
    invalid: int = 0
    omitted: int = 0

    def _record(self, elapsed: float, **fields: Any) -> None:
        if len(self.events) >= MAX_EVENTS:
            self.omitted += 1
            return
        self.events.append({"ms": round(elapsed * 1000), **fields})

    def _bus(self, packet: bytes, elapsed: float) -> None:
        self.bus_frames += 1
        # The same address can be used by multiple device families.
        if packet[3] == self.address and packet[4] & 15 == 12:
            direction = "from_thermostat"
        elif packet[2] == self.address and packet[4] >> 4 == 12:
            direction = "to_thermostat"
        else:
            return
        event = {"direction": direction, "class": packet[0] >> 3, "size": len(packet)}
        # Do not interpret extended or routed frames as simple reports.
        if not packet[0] & 7 and not packet[1] & 128:
            event["opcode"] = f"{packet[5]:02X}"
            if len(packet) == 10 and packet[0] >> 3 in (2, 17, 23):
                event["value"] = int.from_bytes(packet[6:8], "big", signed=True)
            if packet[0] >> 3 == 9:
                event["peer_type"] = (
                    f"{packet[4] >> 4 if direction == 'from_thermostat' else packet[4] & 15:X}"
                )
                if len(packet) == 10:
                    event["payload"] = packet[6:8].hex(" ").upper()
        if self.experimental:
            self._observe_probe(packet, round(elapsed * 1000))
        self._record(elapsed, **event)

    def _observe_probe(self, packet: bytes, ms: int) -> None:
        """Require our echoed query followed by a direct, addressed measurement."""
        if packet[:2] == b"\xc0\x07" and packet[2:5] == bytes((self.address, 1, 0xC0)):
            if packet[5] == 0x37 and "ambient_sent_ms" in self.probe:
                self.probe.setdefault("ambient_echo_ms", ms)
            if packet[5] == 0x62 and "setpoint_sent_ms" in self.probe:
                self.probe.setdefault("setpoint_echo_ms", ms)
        elif (
            packet[:6] == bytes((0xB8, 9, 1, self.address, 0x0C, 0x23))
            and "ambient_echo_ms" in self.probe
            and "status" not in self.probe
            and -500 <= int.from_bytes(packet[6:8], "big", signed=True) <= 1000
        ):
            self.probe.setdefault("ambient_reply_ms", ms)

    def parse(self, body: bytes, elapsed: float) -> dict[str, int] | None:
        """Return a matching WTS snapshot or record a filtered event."""
        header, _, rows = body.partition(_RS)
        cmd, *args = header.split(_GS)
        device = str(self.device).encode()
        try:
            if cmd == b"abm":
                count, data = args
                for packet in _batch(count, data):
                    self._bus(packet, elapsed)
            elif cmd == b"wts" and args == [device]:
                row = rows.split(_RS, 1)[0].split(_GS)
                return {
                    "responding": int(row[0]),
                    "configuration": int(row[2]),
                    "offset_tenths": int(row[3]),
                    "ambient_tenths": int(row[5]),
                    "target_tenths": int(row[7]),
                    "local_off": int(row[9]),
                }
            elif cmd == b"upd":
                if len(args) == 3 and args[:2] == [b"TP", device]:
                    self._record(elapsed, update="TP", value=int(args[2]))
                elif (
                    len(args) == 4
                    and args[0] == b"WT"
                    and args[2] == device
                    and args[1] in (b"O", b"T", b"Z", b"P")
                ):
                    self._record(
                        elapsed, update="WT " + args[1].decode(), value=int(args[3])
                    )
        except (ValueError, IndexError):
            self.invalid += 1
        return None


async def _listen(
    ws: aiohttp.ClientWebSocketResponse, trace: _Trace
) -> ServiceResponse:
    """Use a disposable connection so forwarding cannot outlive this action."""
    loop = asyncio.get_running_loop()
    pending = b""
    query = _frame(b"WTS" + _GS + str(trace.device).encode())
    start = loop.time()

    async def receive() -> dict[str, int] | None:
        nonlocal pending
        msg = await ws.receive()
        if msg.type != aiohttp.WSMsgType.BINARY:
            raise HomeAssistantError(
                "The AVE diagnostic connection closed unexpectedly."
            )
        pending += msg.data
        *messages, pending = pending.split(b"\x04")
        if len(pending) > 65536:
            raise HomeAssistantError("Incomplete AVE diagnostic message.")
        snapshot = None
        for message in messages:
            if len(message) < 5 or _frame(message[1:-3])[:-1] != message:
                trace.invalid += 1
                continue
            body = message[1:-3]
            if body == b"ping":
                await ws.send_bytes(_frame(b"PONG"))
            elif body.startswith(b"nack"):
                raise HomeAssistantError(
                    "The AVE server rejected a diagnostic request."
                )
            else:
                snapshot = trace.parse(body, loop.time() - start) or snapshot
        return snapshot

    async def read_status() -> dict[str, int]:
        async with asyncio.timeout(5):
            await ws.send_bytes(query)
            while (result := await receive()) is None:
                pass
            return result

    before = await read_status()
    start = loop.time()
    await ws.send_bytes(_frame(b"SU3"))
    await ws.send_bytes(_frame(b"ABR\x1dSTM"))

    async def collect_until(deadline: float) -> None:
        timer = asyncio.timeout_at(deadline)
        try:
            async with timer:
                while loop.time() < deadline:
                    await receive()
        except TimeoutError:
            if not timer.expired():
                raise

    if trace.experimental:
        # Only a responding ABTM03C on a single, ordinary zone address.
        if before["responding"] != 1 or ((before["configuration"] >> 1) & 7) != 4:
            trace.probe["status"] = "skipped_model_or_offline"
        elif not _zone_master(trace.address):
            trace.probe["status"] = "skipped_address"
        else:
            await collect_until(start + CONTROL_AT)
            if trace.omitted or loop.time() >= start + WINDOW - CONTROL_WAIT:
                trace.probe["status"] = "skipped_incomplete_window"
            else:
                trace.probe["ambient_sent_ms"] = round((loop.time() - start) * 1000)
                await ws.send_bytes(_read_request(trace.address, 0x37))
                await collect_until(loop.time() + CONTROL_WAIT)
                if "ambient_reply_ms" not in trace.probe:
                    trace.probe["status"] = "skipped_no_ambient_reply"
                elif trace.omitted or loop.time() >= start + WINDOW:
                    trace.probe["status"] = "skipped_incomplete_window"
                else:
                    trace.probe["setpoint_sent_ms"] = round(
                        (loop.time() - start) * 1000
                    )
                    await ws.send_bytes(_read_request(trace.address, 0x62))
                    trace.probe["status"] = "sent_once"
    await collect_until(start + WINDOW)
    await ws.send_bytes(_frame(b"ABR\x1dSPM"))
    after = await read_status()
    return {
        "seconds": WINDOW,
        **({"probe": trace.probe} if trace.experimental else {}),
        "before": before,
        "after": after,
        "bus_frames": trace.bus_frames,
        "invalid_messages": trace.invalid,
        "omitted_events": trace.omitted,
        "events": trace.events,
    }


async def _capture(hass: HomeAssistant, host: str, trace: _Trace) -> ServiceResponse:
    try:
        async with asyncio.timeout(WINDOW + 18):
            async with async_get_clientsession(hass).ws_connect(
                f"ws://{host}:14001", protocols=["binary"], max_msg_size=65536
            ) as ws:
                return await _listen(ws, trace)
    except (TimeoutError, aiohttp.ClientError, OSError) as exc:
        raise HomeAssistantError(
            "Could not complete the AVE thermostat capture. Check the connection and try again."
        ) from exc


@callback
def async_register_capture(hass: HomeAssistant) -> None:
    """Register one administrator-only action with an ephemeral response."""
    active: set[str] = set()

    async def capture(call: ServiceCall) -> ServiceResponse:
        entity = er.async_get(hass).async_get(call.data["entity_id"])
        if (
            not entity
            or entity.domain != "climate"
            or entity.platform != DOMAIN
            or not entity.config_entry_id
        ):
            raise ServiceValidationError("Select an AVE thermostat.")
        entry = hass.config_entries.async_get_entry(entity.config_entry_id)
        if (
            not entry
            or entry.domain != DOMAIN
            or not getattr(entry, "runtime_data", None)
        ):
            raise ServiceValidationError("The AVE integration is not loaded.")
        server: AveWebServer = entry.runtime_data
        thermostat = server.thermostats.get(entity.unique_id)
        if (
            not server.connected
            or thermostat is None
            or thermostat.family != AVE_FAMILY_THERMOSTAT
        ):
            raise ServiceValidationError("Wait for the AVE thermostat to connect.")
        device = thermostat.ave_properties.device_id
        addresses = server.all_thermostats_raw
        address = addresses.get(device, {}).get("address_dec")
        if (
            not isinstance(address, int)
            or not 1 <= address <= 239
            or sum(d.get("address_dec") == address for d in addresses.values()) != 1
        ):
            raise ServiceValidationError(
                "The thermostat needs a unique AVEbus address."
            )
        if entry.entry_id in active:
            raise ServiceValidationError(
                "A capture is already running on this AVE server."
            )
        active.add(entry.entry_id)
        try:
            return await entry.async_create_background_task(
                hass,
                _capture(
                    hass,
                    server.settings.host,
                    _Trace(
                        device, address, experimental=call.data["experimental_query"]
                    ),
                ),
                "AVE thermostat capture",
            )
        finally:
            active.discard(entry.entry_id)

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE,
        capture,
        schema=vol.Schema(
            {
                vol.Required("entity_id"): cv.entity_id,
                vol.Optional("experimental_query", default=False): bool,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
