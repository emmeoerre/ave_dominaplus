## ave_dominaplus — v1.7.0

Highlights

- **Managed plugs** now appear as outlet switches in Home Assistant. You can turn them on and off and see live status updates. **Get managed plugs** is enabled by default and works independently of the light settings. Thanks to @Samiffa for testing on real hardware ([#40](https://github.com/emmeoerre/ave_dominaplus/issues/40)).
- **Power sensors** are experimental. A managed plug, light or dimmer gets a Power sensor when the webserver first reports watts, including 0 W. See the [energy guide](https://github.com/emmeoerre/ave_dominaplus/blob/v1.7.0/README.md#track-energy-in-kwh) to estimate kWh in Home Assistant.
- **Diagnostics** now show which devices report power and their latest readings under `runtime.power`.
- **Device registry** updates fix the `via_device` deprecation warning at startup on newer Home Assistant versions. Existing entity IDs, device relationships and custom names are preserved ([#38](https://github.com/emmeoerre/ave_dominaplus/issues/38)).
- **Branding** now includes a local icon and logo. Thanks to @frenck ([#37](https://github.com/emmeoerre/ave_dominaplus/pull/37)).

After updating in HACS, restart Home Assistant. No manual migration is needed.
