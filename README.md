# AVE Dominaplus for Home Assistant

Control lights, managed plugs, shutters and thermostats, run scenarios and
monitor motion through your AVE webserver. The integration runs locally and
uses WebSocket updates. You can use it without an AVE Cloud account.

[Installation](#installation) · [Supported devices](#supported-devices) ·
[Power and energy](#power-and-energy) · [Troubleshooting](#troubleshooting) ·
[Example automations](#example-automations)

## Installation

### Before you start

- [HACS metadata](hacs.json) specifies Home Assistant 2025.2.4 or later
  and HACS 2.0.5 or later for HACS installation.
- Home Assistant must be able to reach the AVE webserver over local HTTP
  and WebSocket (`ws://<host>:14001`). The integration uses `/bridge.php`,
  `/revealcode.php` and `/systeminfo.php` for setup and device information.
- Testing has used webservers with **autologin** enabled. The integration
  does not implement a browser login flow.
- Motion sensors and alarm areas require compatible alarm units connected to
  the AVE webserver.

### Install and connect

**HACS** — Search for **AVE Dominaplus** in HACS and download it.
If it isn't listed, add `https://github.com/emmeoerre/ave_dominaplus` as a
custom repository of type **Integration**.

**Manual installation** — Copy the `custom_components/ave_dominaplus`
folder from the [release](https://github.com/emmeoerre/ave_dominaplus/releases)
into the `custom_components` directory under your Home Assistant configuration
folder. Check that `custom_components/ave_dominaplus/manifest.json` exists.

After either installation method, connect to the webserver.

1. Restart Home Assistant.
2. Open **Settings → Devices & services**. Configure the discovered AVE
   webserver, or choose **Add integration → AVE Dominaplus**.
3. Confirm the webserver's IPv4 address or hostname, choose which devices to
   import and submit the form. Look for the **Status** connectivity sensor on
   the Dominaplus hub.

To change these settings later, open the AVE entry menu and select
**Reconfigure**. Check the address and all options before saving.

## Supported devices

| AVE device | Home Assistant entities and controls | Setup option |
| --- | --- | --- |
| Webserver | Hub connectivity binary sensor | Always present |
| On/off light | Switch by default. Turn off **On/Off lights as switches** to create lights instead. | Get lights |
| Dimmer | Light with on/off and brightness controls | Get lights |
| Managed plug | Outlet switch with on, off, toggle and live state | Get managed plugs |
| Metered light, dimmer or plug (experimental) | [Power sensor in watts](#power-and-energy) on the same device | Follows the device's setting |
| Shutter, blind or window | Cover with open, close and stop controls | Get covers |
| Thermostat | Climate entity and read-only Offset sensor in °C | Get thermostats |
| Scenario | Run button and Running binary sensor | Get scenarios |
| Alarm area | Motion binary sensor | Get antitheft sensor areas |
| Individual alarm sensor | Motion binary sensor created on its first event | Get individual antitheft sensors |

**Managed plugs** are AVE family 9. **Get managed plugs** is enabled by
default and works independently of both light settings. To test a plug,
identify it in the AVE web interface first. Use an empty outlet or a lamp.
Switch it from each interface and verify the other one updates.

**Dimmer groups** can update the brightness of individual dimmer lights
when the webserver sends a group event. Each dimmer needs a unique decimal
bus address in the device list. The integration skips ambiguous addresses.
Group updates have been tested with simulated messages only.

**Covers** report discrete states. Home Assistant shows 0% for closed, 100%
for open and 50% for intermediate or moving states. Treat 50% as a
placeholder. The integration cannot set a target percentage.

**Thermostats** support Heat (winter), Cool (summer) and Off where available.
Setting the target temperature selects **Manual**. Select **Schedule** to
follow the webserver schedule again. Fan speed is read-only. Adjust the
offset on the physical thermostat.

**Motion sensors** expose `last_revealed` and `last_cleared` timestamps.
Individual sensors use generated names, so you may want to rename them
after discovery. Alarm arming and triggered states are outside the scope
of these motion sensors.

Other unsupported features include RGB/RGBW and DALI controls, AVE area
import, economizer controls and importing AVE energy charts.

## Power and energy

### Find a power sensor

Power metering is experimental. The integration detects it automatically
on devices that report watts. Feedback from metered installations is welcome.

Open the device in Home Assistant and look for **Power** (W). The sensor
appears when the webserver first reports a valid watt reading for that
device, including **0 W**. This works for managed plugs, dimmers and binary
lights, even when the light appears as a switch.

An on/off state alone tells us nothing about a device's wattage. Some
actuators only report switching. After a disconnect, the sensor stays
unavailable until the webserver reports power again. If you see no reading,
[check the power diagnostics](#missing-power-readings).

### Track energy in kWh

The integration reports instantaneous power in **watts**. Home Assistant can
estimate energy in **kilowatt-hours** from these readings. For example, a
100 W lamp running for two hours uses 0.2 kWh.

**From the Energy dashboard** — In **Settings → Dashboards → Energy**, add
an individual device and select its **Power** sensor. Save and, if prompted,
choose **Create** or **Use sensor** to reuse an existing total. See the
[Home Assistant Energy FAQ](https://www.home-assistant.io/docs/energy/faq/#using-a-power-sensor-or-a-flow-rate-sensor).

**With an Integral helper** — Use this route if the dashboard only accepts
energy sensors or if you want to choose the calculation method. You only
need one helper per power sensor.

1. Go to **Settings → Devices & services → Helpers → Create helper** and
   search for **Integral** (Riemann sum).
2. Choose the device's **Power** sensor in W and give the helper a name,
   such as `Desk lamp energy`.
3. Set **Metric prefix** to `k` and **Integration time** to hours (`h`).
   Choose **Left** for a load that switches between steady levels, such
   as a lamp. **Trapezoidal** suits frequently sampled, gradually changing
   loads.
4. Optionally set **Max sub-interval** to five minutes to update the total
   during long periods of constant power. This uses the last known reading
   without requesting a new measurement from AVE.
5. Save, check that the new sensor displays **kWh**, then select it under
   individual devices in the Energy dashboard.

The [Integral helper](https://www.home-assistant.io/integrations/integration/)
keeps its total across restarts. Counting starts when the helper is created.
It cannot recover earlier AVE history, and sparse readings or connection
gaps can affect the estimate.

## Names and areas

**Use names from webserver** uses AVE names where available. Turn it off to
use translated labels such as `Light 34`, `Managed plug 12` or `Thermostat 7`.
Primary entities use the device name. Additional entities have labels such as
**Power**, **Run**, **Running** and **Offset**.

Home Assistant assigns entity IDs on creation. The integration preserves
existing IDs and user-defined names when updating device labels. Unnamed
primary entities inherit the device's area. On setup, the integration moves
legacy area assignments to the device if its area is unset or matches.

If Home Assistant warns that an entity has an area but no name of its own,
set the intended area on the device and clear the entity's area. Give the
entity a separate name if it needs its own area.

## Troubleshooting

### Missing power readings

1. Check that the corresponding light or plug is enabled and appears in
   Home Assistant. Look for watts on that same device in the AVE interface
   while a load is running.
2. Open **Settings → Devices & services → AVE Dominaplus**. Select
   **Download diagnostics** from the entry menu and find `runtime.power`.
3. Compare the readings below with the AVE interface. Counts start again
   when the integration reloads.

| Diagnostic field | What to check |
| --- | --- |
| `eligible_devices` | Number of discovered, enabled plugs, lights and dimmers. This includes devices without meters. |
| `messages_received` | Total power messages received. Zero means no reports have arrived yet. |
| `invalid_messages` | Reports the integration could not parse. |
| `unmatched_messages` | Reports that could not be linked to a known, enabled control. |
| `devices` | Each reporting device's ID, family, report count and latest watts. Families 1, 2 and 9 are lights, dimmers and managed plugs respectively. |

For a power issue, include the integration and Home Assistant versions,
whether AVE shows watts, and the relevant `runtime.power` fields. Review
diagnostics for private information before sharing. A full log is usually
unnecessary for this check.

### Other issues

- **Missing devices** — Check the [setup options](#supported-devices) and
  reload the entry. Individual alarm sensors need an event before discovery.
  Some alarm units resume reporting only after a normal arm/disarm cycle
  following a power outage.
- **Disconnected hub** — **Status** turns on when the webserver returns the
  device list. If the list takes more than 15 seconds, the integration closes
  the socket and retries automatically. Download the entry diagnostics and
  check `runtime.websocket`. If `open` is true but `discovery_complete` is
  false, the socket is open and discovery is pending. A rising
  `discovery_timeouts` count means the device list repeatedly failed to arrive.
  Check local network access if the socket stays closed.
- **Missing live updates** — In `runtime.websocket`, `last_discovery_ms` is the
  duration of the last successful discovery. `last_upd_at` is the UTC time
  of the last processed `UPD` message. Quiet systems may go a while between
  updates. The counters group received messages by command, updates by
  subtype, rejections (`nacks`) by command and unknown messages by short tag.
  They survive reconnects and reset when the entry reloads.
- **Thermostat changes made on the wall** — Some webservers do not reflect
  local target changes. Compare the AVE web interface with Home Assistant
  and see [issue #35](https://github.com/emmeoerre/ave_dominaplus/issues/35).
- **Duplicate entities after editing the AVE configuration** — Removing a
  device can renumber other AVE device IDs. Check affected automations and
  see [issue #15](https://github.com/emmeoerre/ave_dominaplus/issues/15).
- **Multiple installations** — Multiple webservers for one installation are
  supported. Separate installations may have conflicting device IDs.

## Example automations

Replace the example entity IDs with your own. The first example assumes
the corridor light is exposed as a light. For a switch, use `switch.turn_on`
and the corresponding `switch.` entity ID.

### Turn on a corridor light on motion

```yaml
automation:
  - alias: AVE - Turn on corridor light on motion
    triggers:
      - trigger: state
        entity_id: binary_sensor.ave_dominaplus_antitheft_area_12
        to: "on"
    actions:
      - action: light.turn_on
        target:
          entity_id: light.corridoio
```

### Close shutters when everyone leaves

```yaml
automation:
  - alias: AVE - Close shutters when everyone leaves
    triggers:
      - trigger: state
        entity_id: group.family
        to: "not_home"
    actions:
      - action: cover.close_cover
        target:
          entity_id:
            - cover.sala
            - cover.camera
            - cover.cucina
```

## Removal

Remove the AVE entry from **Settings → Devices & services**. Uninstall the
integration in HACS or remove the manually installed
`custom_components/ave_dominaplus` directory, then restart Home Assistant.
Review any energy helpers or automations that used the removed entities.

## Support and development

Search [existing issues](https://github.com/emmeoerre/ave_dominaplus/issues)
before opening a report. Use the issue template or join the
[community Discord](https://discord.gg/PQ52jwV6BX).

The integration uses Home Assistant's asynchronous `aiohttp` client and
`defusedxml` for XML parsing. It needs no vendor cloud SDK.
See the [contributing guide](CONTRIBUTING.md) and
[VS Code setup for Windows and WSL](docs/development/vscode-windows.md).

Released under the [MIT License](LICENSE).
