# Register map and readings

This map is for single-phase Sunsynk / Deye low-voltage hybrid inverters (the
SUN-xK-SG0xLP1 family, also sold under other brands). The 3.6, 5 and 8 kW
models are widely reported to share it, and other single-phase sizes usually
do too. Verify with `--once` (see the README) on any model not listed here.
Values are read as **holding registers (function code 3)** in three blocks
on every poll:

| Block | Registers |
|---|---|
| 1 | 59 – 119 |
| 2 | 150 – 199 |
| 3 | 244 |

(Same three reads as before. The lifetime totals and grid status below sit
inside these blocks, so they add no extra Modbus traffic.)

The serial number (registers 3–7, ASCII) is read once at start-up as a
connection check.

> **Three-phase inverters use a different register map and are not supported.**

## Readings

Sign conventions match Solar Assistant:
* `grid_power`: **positive = importing**, negative = exporting
* `battery_power`: **positive = discharging**, negative = charging

| Field | Register(s) | Scaling | Unit | Notes |
|---|---|---|---|---|
| `pv1_power` | 186 | ×1 | W | |
| `pv2_power` | 187 | ×1 | W | |
| `pv_power` | 186 + 187 | ×1 | W | Total PV |
| `pv1_voltage` | 109 | ÷10 | V | |
| `pv1_current` | 110 | ÷10 | A | |
| `pv2_voltage` | 111 | ÷10 | V | |
| `pv2_current` | 112 | ÷10 | A | |
| `grid_power` | 169 | signed | W | + import / − export |
| `grid_ct_power` | 172 | signed | W | External CT reading |
| `grid_ld_power` | 167 | signed | W | Diagnostic only; not reliable on single-phase models |
| `grid_import_power` | 169 | max(0, x) | W | Import only, 0 when exporting |
| `grid_export_power` | 169 | max(0, −x) | W | Export only, 0 when importing |
| `grid_voltage` | 150 | ÷10 | V | |
| `grid_frequency` | 79 | ÷100 | Hz | |
| `inverter_power` | 175 | signed | W | Inverter output |
| `load_power_essential` | 178 | signed | W | Load on the inverter's load/backup output |
| `load_power_non_essential` | 172 − 169 | derived, ≥ 0 | W | Grid-side loads, e.g. an EV charger (see below) |
| `load_power` | essential + non-essential | derived | W | Total house load |
| `battery_soc` | 184 | ×1 | % | |
| `battery_voltage` | 183 | ÷100 | V | |
| `battery_current` | 191 | signed ÷100 | A | |
| `battery_power` | 190 | signed | W | + discharge / − charge |
| `battery_temperature` | 182 | (x − 1000) ÷ 10 | °C | |
| `dc_temperature` | 90 | (x − 1000) ÷ 10 | °C | Inverter DC side (heatsink) |
| `ac_temperature` | 91 | (x − 1000) ÷ 10 | °C | Inverter AC side |
| `pv_energy_today` | 108 | ÷10 | kWh | Resets at midnight (inverter clock) |
| `grid_import_today` | 76 | ÷10 | kWh | |
| `grid_export_today` | 77 | ÷10 | kWh | |
| `battery_charge_today` | 70 | ÷10 | kWh | |
| `battery_discharge_today` | 71 | ÷10 | kWh | |
| `load_energy_today` | 84 | ÷10 | kWh | |
| `pv_energy_total` | 96 + 97 | 32-bit ÷10 | kWh | Lifetime |
| `grid_import_total` | 78 + 80 | 32-bit ÷10 | kWh | Lifetime (79 is frequency) |
| `grid_export_total` | 81 + 82 | 32-bit ÷10 | kWh | Lifetime |
| `battery_charge_total` | 72 + 73 | 32-bit ÷10 | kWh | Lifetime |
| `battery_discharge_total` | 74 + 75 | 32-bit ÷10 | kWh | Lifetime |
| `load_energy_total` | 85 + 86 | 32-bit ÷10 | kWh | Lifetime |
| `grid_connected` | 194 | ≠ 0 | true/false | Grid connected status |
| `problem` | 59 | 3 or 4 | true/false | Inverter in Alarm or Fault |
| `running_state` | 59 | code | – | 0 Standby, 1 Self-test, 2 Normal, 3 Alarm, 4 Fault |
| `device_mode` | 59 | text | – | Text form of `running_state` |
| `work_mode_code` | 244 | code | – | 0, 1 or 2 |
| `work_mode` | 244 | text | – | 0 Selling first, 1 Zero export to load, 2 Zero export to CT |

32-bit totals are stored low word first: value = (low + high × 65536) ÷ 10.

## Derived values

* **`load_power_non_essential`** is calculated, not read: the external CT's
  total (172) minus the inverter's own grid-port power (169). It is clamped at
  zero. Without a CT fitted it reads 0. Versions before 1.2.1 subtracted
  register 167 instead, which over-stated the load on real inverters.
* **`load_power`** is essential + non-essential, i.e. the whole house. This
  matches Solar Assistant's `load_power` topic.

## Caveats

* The **work mode** labels for register 244 are taken from community register
  maps and may differ between firmware versions. Compare `work_mode` with the
  inverter's System Mode screen.
* Daily energy counters come from the inverter and reset on **its** clock.
  Keep the inverter's time correct.
* Access is **read-only**, except for the optional Battery mode control
  ([control.md](control.md)), which can write only register 211 and the
  time-of-use program registers 268–279.

## Reporting other models

If your inverter gives odd values, please open an issue at
https://github.com/Millardiang/weewx-sunsynk/issues
with the model, firmware version and the output of `--once`.

## Sources

The lifetime-total registers are cross-checked against the field table of
[sunsniff](https://docs.rs/crate/sunsniff/latest/source/fields.csv), and
register 194 against community ESPHome configurations. The register map
follows the community-maintained definitions used by
[kellerza/sunsynk](https://github.com/kellerza/sunsynk) (Home Assistant
add-on) and discussions on [powerforum.co.za](https://powerforum.co.za/).
Wiring guidance follows the
[Solar Assistant help pages](https://solar-assistant.io/help).
