## AVE Dominaplus v1.7.0-beta1

This opt-in prerelease includes the device registry fix and experimental support for managed plugs and power readings. Please help verify the new features on AVE hardware.

- **Managed plugs** ([#40](https://github.com/emmeoerre/ave_dominaplus/issues/40)) appear as outlet switches with on, off, toggle and live status. **Get managed plugs** is enabled by default and independent of the light settings.
- **Power sensors** appear on managed plugs, lights and dimmers when the webserver reports watts, including 0 W. Devices that only report on/off state keep their existing controls. The [energy guide](https://github.com/emmeoerre/ave_dominaplus/blob/v1.7.0-beta1/README.md#track-energy-in-kwh) explains how to estimate kWh in Home Assistant.
- **Diagnostics** include a `runtime.power` section with reporting device IDs, families, counts and latest watts.
- **Device registry** ([#38](https://github.com/emmeoerre/ave_dominaplus/issues/38)) uses the newer parent-device API where available to address the startup deprecation warnings. Existing IDs, device relationships and custom names are preserved.

### Install or roll back

In HACS, open the AVE Dominaplus menu, choose **Redownload**, select **v1.7.0-beta1** under **Need a different version?** and restart Home Assistant after downloading. To roll back, repeat with **v1.6.1**. No manual device migration is needed.

### What to test

Check that the expected outlets appear. Try an empty outlet or a lamp and verify that changes from each interface appear in the other. If AVE displays watts, compare them with the Power sensor. Please share feedback on [#40](https://github.com/emmeoerre/ave_dominaplus/issues/40) and report any remaining device registry warnings on [#38](https://github.com/emmeoerre/ave_dominaplus/issues/38).
