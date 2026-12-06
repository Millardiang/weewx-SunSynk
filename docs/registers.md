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
| `grid_ld_power` | 167 | signed | W | Inverter grid-port power |
| `grid_voltage` | 150 | ÷10 | V | |
| `grid_frequency` | 79 | ÷100 | Hz | |
| `inverter_power` | 175 | signed | W | Inverter output |
| `load_power_essential` | 178 | signed | W | Load on the inverter's load/backup output |
| `load_power_non_essential` | 172 − 167 | derived, ≥ 0 | W | Grid-side loads (see below) |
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
| `running_state` | 59 | code | – | 0 Standby, 1 Self-test, 2 Normal, 3 Alarm, 4 Fault |
| `device_mode` | 59 | text | – | Text form of `running_state` |
| `work_mode_code` | 244 | code | – | 0, 1 or 2 |
| `work_mode` | 244 | text | – | 0 Selling first, 1 Zero export to load, 2 Zero export to CT |

## Derived values

* **`load_power_non_essential`** is calculated, not read: the external CT's
  total minus what the inverter's grid port is importing or exporting. It is
  clamped at zero. Without a CT fitted it reads 0. Check it against the
  inverter display after installation.
* **`load_power`** is essential + non-essential, i.e. the whole house. This
  matches Solar Assistant's `load_power` topic.

## Caveats

* The **work mode** labels for register 244 are taken from community register
  maps and may differ between firmware versions. Compare `work_mode` with the
  inverter's System Mode screen.
* Daily energy counters come from the inverter and reset on **its** clock.
  Keep the inverter's time correct.
* All access is **read-only**. This project never writes to the inverter.

## Reporting other models

If your inverter gives odd values, please open an issue at
https://github.com/Millardiang/weewx-sunsynk/issues
with the model, firmware version and the output of `--once`.

## Sources

The register map follows the community-maintained definitions used by
[kellerza/sunsynk](https://github.com/kellerza/sunsynk) (Home Assistant
add-on) and discussions on [powerforum.co.za](https://powerforum.co.za/).
Wiring guidance follows the
[Solar Assistant help pages](https://solar-assistant.io/help).
