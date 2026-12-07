# Changelog

## 1.2.0 - 2026-12-06

* Home Assistant discovery now uses **device-based discovery**: one retained message
  (`homeassistant/device/sunsynk_<serial>/config`) instead of one per entity, as current
  Home Assistant releases recommend
* Automatic migration from 1.1.0's per-entity topics using Home Assistant's
  `migrate_discovery` procedure. Entity IDs, history and settings are kept.
* Home Assistant guide rewritten for current releases: Apps (formerly add-ons), the
  discovered MQTT integration, broker logins, Container/Core installs, troubleshooting

## 1.1.0 - 2026-12-06

* **MQTT with Home Assistant discovery** (optional `[[MQTT]]` subsection, needs paho-mqtt):
  the inverter appears as one device with 41 sensors and 2 binary sensors, with no YAML.
  Discovery is re-sent when Home Assistant restarts. Entities go unavailable when the
  inverter stops answering.
* New readings: lifetime energy totals (`pv_energy_total`, `grid_import_total`,
  `grid_export_total`, `battery_charge_total`, `battery_discharge_total`,
  `load_energy_total`), `grid_import_power`, `grid_export_power`,
  `grid_connected`, `problem`
* Installer sets `extractor = last` for the lifetime totals
* New docs/home-assistant.md

## 1.0.0 - 2026-12-06

First release.

* Direct Modbus RTU (RS485) polling of single-phase Sunsynk/Deye hybrid inverters
* Solar Assistant–compatible `solar_data.json`, written atomically
* Readings added to WeeWX LOOP packets, with unit groups and temperature conversion
* `connected` flag, stale-data detection, automatic reconnection
* `weectl extension install` support, with accumulator settings for daily counters
* Standalone `--once` test mode
