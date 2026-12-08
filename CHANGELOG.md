# Changelog

## 1.5.0 - 2026-12-08

* **Optional EV charger data** (`[[EV]]`, off by default, needs `[[MQTT]]`): reads
  JSON from `<prefix>/ev/state`, normally sent by Home Assistant. Adds an `ev`
  block to `solar_data.json` and `ev_power` / `ev_session_energy` to LOOP packets.
* With `load_includes_ev = true` (CT clamp before the split to the charger), the
  house load is split into house and car: non-essential = EV power, essential =
  inverter load − EV power, total unchanged. Falls back to the inverter's own
  figures after `stale_after` seconds without data; ignores retained messages.
* Example Home Assistant automation that publishes Hypervolt readings
  (`examples/ha-automation-ev-publish.yaml`)
* New docs/ev.md

## 1.4.0 - 2026-12-07

* **Optional Battery mode control** (`[[Control]]`, off by default): a Home Assistant
  select with Normal / Hold / Hold + grid charge, e.g. to stop the house battery
  feeding an EV charger on the grid side. Writes only register 211 and the
  time-of-use program registers 268-279; saves the originals first and restores them
  exactly; changes only the grid-charge bits in 274-279; reads back every write;
  reverts to Normal at start-up after a crash, after `max_hold_hours`, and when MQTT
  is down for `mqtt_timeout_minutes`; ignores retained commands.
* Example Home Assistant automation for Intelligent Octopus Go + Hypervolt
  (`examples/ha-automation-ev-battery.yaml`)
* New docs/control.md

## 1.3.0 - 2026-12-07

* **Solar Assistant layout now matches what Solar Assistant actually publishes** on
  Sunsynk/Deye, which DivumWX's cards rely on: `load_power_non-essential` carries the
  **total** load, `load_power` the grid-side circuit, and battery power and current are
  **+ charging / − discharging**. Before, the DivumWX Inverter box showed 0 W, the
  Non-Essential box showed the total, and a discharging battery showed as "Charging".
  Checked against the author's own inverter and the DivumWX card code.
* New `alltime`, `today_peak` and `today_pv_peak` blocks in `solar_data.json`, worked out
  as DivumWX's Solar Assistant MQTT service did (DivumWX All Time / Peak rows)
* New `field_names = solar_assistant`: LOOP fields with the old service's names, meanings
  and signs, so an existing DivumWX extras database carries on seamlessly
* New options `solar_array_watts`, `alltime_binding`

## 1.2.1 - 2026-12-07

* Fix: non-essential load (and so total `load_power`) is now CT (172) minus the
  inverter's grid port (169). Register 167 gave a phantom ~290 W on a real
  inverter with the EV charger idle. Checked against the inverter's own display.
* pymodbus byte-level DEBUG logging is silenced even when WeeWX `debug = 1`
  (set `log_pymodbus = true` in `[SunsynkModbus]` to see it)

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
