# solar_data.json format

The file mimics the data Solar Assistant publishes over MQTT, collected into
one JSON document. Skins and pages written for Solar Assistant data (for
example DivumWX) can read it without changes.

The file is rewritten after every poll. Each write is atomic (written to a
temporary file and then renamed), so a web page never reads a half-written
file.

## Structure

```json
{
  "last_updated": "2026-12-06T10:52:47+00:00",
  "connected": true,
  "message_count": 34,
  "packet_count": 34,
  "unique_topics": 30,
  "serial": "2207123456",
  "source": "weewx-sunsynk 1.3.0 /dev/ttyUSB0 id 1",
  "data": {
    "solar_assistant/inverter_1/pv_power/state": {
      "value": 2300,
      "timestamp": "2026-12-06T10:52:47+00:00"
    },
    "...": "..."
  }
}
```

| Key | Meaning |
|---|---|
| `last_updated` | ISO-8601 local time of the last **successful** inverter read |
| `connected` | `true` if a successful read happened within `stale_after` seconds |
| `message_count` | Read attempts since start |
| `packet_count` | Successful reads since start |
| `unique_topics` | Number of entries in `data` |
| `serial` | Inverter serial number |
| `data` | One entry per reading, keyed by Solar Assistant topic name |

When the inverter stops answering, the file keeps the last good values but
`connected` becomes `false`. Check `connected` before showing values as live.

A full sample is in [`examples/solar_data.example.json`](../examples/solar_data.example.json).

## Topics

> **Solar Assistant's names are not what they seem.** On Sunsynk/Deye,
> Solar Assistant publishes the **total** load as `load_power_non-essential`
> and the grid-side (non-essential) circuit as `load_power`, and reports
> battery power and current as **+ charging / − discharging** (the inverter
> itself uses the opposite). This file reproduces that exactly, so skins built
> on real Solar Assistant data (such as DivumWX) show the right figures. The
> field names in the second column are this project's own. See
> [registers.md](registers.md).

| Topic (`solar_assistant/…/state`) | Field | Unit |
|---|---|---|
| `inverter_1/pv_power` | `pv_power` | W |
| `inverter_1/pv_power_1` | `pv1_power` | W |
| `inverter_1/pv_power_2` | `pv2_power` | W |
| `inverter_1/pv_voltage_1` | `pv1_voltage` | V |
| `inverter_1/pv_current_1` | `pv1_current` | A |
| `inverter_1/pv_voltage_2` | `pv2_voltage` | V |
| `inverter_1/pv_current_2` | `pv2_current` | A |
| `inverter_1/grid_power` | `grid_power` | W, + import / − export |
| `inverter_1/grid_power_ct` | `grid_ct_power` | W |
| `inverter_1/grid_voltage` | `grid_voltage` | V |
| `inverter_1/grid_frequency` | `grid_frequency` | Hz |
| `inverter_1/load_power` | `load_power_non_essential` | W, grid-side circuit (e.g. EV charger) |
| `inverter_1/load_power_essential` | `load_power_essential` | W, essential (backup) circuit |
| `inverter_1/load_power_non-essential` | `load_power` | W, **total** of both circuits |
| `inverter_1/inverter_power` | `inverter_power` | W |
| `inverter_1/battery_voltage` | `battery_voltage` | V |
| `inverter_1/battery_current` | `battery_current`, sign reversed | A, + charging / − discharging |
| `inverter_1/temperature` | `dc_temperature` | °C |
| `inverter_1/ac_temperature` | `ac_temperature` | °C |
| `inverter_1/device_mode` | `device_mode` | text |
| `inverter_1/work_mode` | `work_mode` | text |
| `total/battery_power` | `battery_power`, sign reversed | W, **+ charging / − discharging** |
| `total/battery_state_of_charge` | `battery_soc` | % |
| `total/battery_temperature` | `battery_temperature` | °C |
| `total/battery_energy_in` | `battery_charge_today` | kWh |
| `total/battery_energy_out` | `battery_discharge_today` | kWh |
| `total/grid_energy_in` | `grid_import_today` | kWh |
| `total/grid_energy_out` | `grid_export_today` | kWh |
| `total/load_energy` | `load_energy_today` | kWh |
| `total/pv_energy` | `pv_energy_today` | kWh |

Values in the JSON file are always in these units. The WeeWX unit system
doesn't affect them.

The inverter's own lifetime counters and the grid-connected/problem flags have
no Solar Assistant topic, so they're not in `data`. They are available in
WeeWX LOOP packets and on MQTT.

## All-time and peak blocks

Next to `data`, the file carries the three blocks the old Solar Assistant
MQTT service added, which DivumWX's *All Time*, *Peak Usage* and *Peak
Efficiency* rows read:

```jsonc
"alltime": {
  "since": 1733011200,             // first day with saved data (epoch)
  "usage_estimated_days": 3,       // days with no saved usage (see below)
  "generation": 13612.4,           // kWh: PV
  "import": 18631.2,               // kWh: from the grid
  "export": 7098.4,                // kWh: to the grid
  "usage": 21870.9,                // kWh: house load
  "peak_power": 9850,              // W: highest total load ever
  "peak_time": 1752241200,
  "pv_peak_power": 3920,           // W: highest PV power ever
  "pv_peak_time": 1750076400,
  "pv_peak_efficiency": 96.8       // % of the rated array watts
},
"today_peak":    {"power": 2410, "time": 1796665200},
"today_pv_peak": {"power": 1220, "time": 1796648400, "efficiency": 30.1}
```

* **All-time energy** is worked out exactly as the old service did it: the
  sum of each past day's final `*_today` total, read from the daily summaries
  of the WeeWX database, plus today's live counters. With DivumWX installed
  the database is its **extras database**; otherwise WeeWX's main one. Set
  `alltime_binding` to choose (see [configuration.md](configuration.md)).
* **Usage** on days where no load total was saved is estimated from the
  energy balance (PV + import + battery out − export − battery in);
  `usage_estimated_days` counts them.
* **Peaks** are followed live on every poll, so short spikes between archive
  records count, and are picked up again from the database after a restart.
  Total load is used for `peak_power`.
* **Efficiency** is PV power as a percentage of the array's rated watts:
  `solar_array_watts` in `[SunsynkModbus]`, or else in `[DivumWXCards]`. It
  is `null` when neither is set.
* Each block is `null` until there's something to show (e.g. no PV peak
  before sunrise).

## EV block

With `[[EV]]` enabled, an `ev` object holds the latest charger reading
(`charging`, `power` W, `session_energy` kWh, `current`, `voltage`, `cars`,
`last_updated`, `connected`). It is `null` when `[[EV]]` is off or no message has
arrived since start-up. See [ev.md](ev.md).

## Reading it

### PHP

```php
<?php
$json = json_decode(file_get_contents('./jsondata/solar_data.json'), true);
$d    = $json['data'];
$v    = fn($t) => $d["solar_assistant/$t/state"]['value'] ?? null;

$pv      = $v('inverter_1/pv_power');
$total   = $v('inverter_1/load_power_non-essential');   // total load
$soc     = $v('total/battery_state_of_charge');
$battery = $v('total/battery_power');   // > 0 charging, < 0 discharging
$grid    = $v('inverter_1/grid_power'); // < 0 exporting
$live    = $json['connected'];
```

### JavaScript

```js
const r = await fetch('jsondata/solar_data.json', {cache: 'no-store'});
const j = await r.json();
const v = t => j.data[`solar_assistant/${t}/state`]?.value;
console.log(v('inverter_1/pv_power'), v('total/battery_state_of_charge'), j.connected);
```

### Python

```python
import json
j = json.load(open("solar_data.json"))
v = lambda t: j["data"].get(f"solar_assistant/{t}/state", {}).get("value")
print(v("inverter_1/pv_power"), j["connected"])
```
