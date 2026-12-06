# Changelog

## 1.0.0 - 2026-12-06

First release.

* Direct Modbus RTU (RS485) polling of single-phase Sunsynk/Deye hybrid inverters
* Solar Assistant–compatible `solar_data.json`, written atomically
* Readings added to WeeWX LOOP packets, with unit groups and temperature conversion
* `connected` flag, stale-data detection, automatic reconnection
* `weectl extension install` support, with accumulator settings for daily counters
* Standalone `--once` test mode
