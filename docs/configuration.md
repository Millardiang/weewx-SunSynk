# Configuration (WeeWX)

All settings live in the `[SunsynkModbus]` section of `weewx.conf`. The
installer adds this section with sensible defaults.

```ini
[SunsynkModbus]
    enable = true
    port = /dev/ttyUSB0
    modbus_id = 1
    baudrate = 9600
    timeout = 3
    poll_interval = 10
    stale_after = 60
    # json_path = /var/www/html/divumwx/jsondata/solar_data.json
    update_loop = true
    # loop_fields = pv_power, battery_soc, pv_energy_today

    [[MQTT]]
        enable = false
        host = localhost
        port = 1883
        username = ""
        password = ""
        prefix = sunsynk
        ha_discovery = true
        discovery_prefix = homeassistant
        device_name = Sunsynk Inverter
```

| Option | Default | Description |
|---|---|---|
| `enable` | `true` | Set to `false` to switch the service off without removing it. |
| `port` | `/dev/ttyUSB0` | Serial device of the USB-RS485 adapter. A `/dev/serial/by-id/...` path is recommended. |
| `modbus_id` | `1` | Inverter Modbus ID (*Advanced → Parallel → Modbus SN* on the inverter). |
| `baudrate` | `9600` | Fixed at 9600 on Sunsynk/Deye. |
| `timeout` | `3` | Seconds to wait for each Modbus reply. |
| `poll_interval` | `10` | Seconds between inverter reads. 5–10 s is a good range. Each read takes about 0.5 s. |
| `stale_after` | `60` | Seconds without a successful read before data counts as stale: `connected` becomes `false` and LOOP packets stop receiving values. |
| `json_path` | `HTML_ROOT/jsondata/solar_data.json` | Where to write the JSON file. Set to `none` to disable the file. The folder is created if missing and must be writable by the WeeWX user. |
| `update_loop` | `true` | Add readings to WeeWX LOOP packets. |
| `loop_fields` | all numeric fields | Comma-separated list to limit which readings go into LOOP packets (names as they appear in the packet). |
| `field_names` | `native` | `native`: this project's names (see [registers.md](registers.md)). `solar_assistant`: the names, meanings and signs the old Solar Assistant MQTT service used, so an existing DivumWX extras database carries on seamlessly. See below. |
| `solar_array_watts` | from `[DivumWXCards]` | Rated PV array watts, for the peak-efficiency figures. |
| `alltime_binding` | `auto` | Database for the all-time totals: DivumWX's extras database if present, else `wx_binding`. Or name a binding. |
| `log_pymodbus` | `false` | `true` shows pymodbus's byte-level debug output (very verbose). |

Polling runs in its own thread, so a slow or absent inverter never delays
WeeWX's own loop.

## Moving from the Solar Assistant MQTT service (DivumWX)

If you used DivumWX's `solar_assistant_mqtt` service before, its readings are
saved in DivumWX's **extras database** under its own names. Set

```ini
[SunsynkModbus]
    field_names = solar_assistant
```

and weewx-sunsynk feeds WeeWX exactly as that service did, so your solar
charts and *All Time* figures carry on without a gap:

| Old service / extras column | Meaning | weewx-sunsynk native name |
|---|---|---|
| `pv_power_1`, `pv_power_2` | PV string power | `pv1_power`, `pv2_power` |
| `pv_voltage_1/2`, `pv_current_1/2` | PV string voltage, current | `pv1_voltage` … `pv2_current` |
| `battery_temp` | battery °C (stored as °C, no conversion) | `battery_temperature` |
| `inverter_temp` | inverter °C (as above) | `dc_temperature` |
| `grid_power_ct`, `grid_power_ld` | CT and inverter-port grid power | `grid_ct_power`, `grid_ld_power` |
| `load_power` | **grid-side** circuit (e.g. EV charger) | `load_power_non_essential` |
| `load_power_non_essential` | **total** load | `load_power` |
| `battery_power`, `battery_current` | **+ charging** / − discharging | same names, sign reversed |
| everything else (`pv_power`, `battery_soc`, `grid_power`, `*_today`, …) | unchanged | same |

Fields the old service never had (lifetime totals, `grid_import_power`,
`grid_connected`, …) keep their native names. Two of them, `grid_import_total`
and `battery_discharge_total`, already have columns in the extras database
and start filling in.

Then remove `user.solar_assistant_mqtt.SolarAssistantMQTT` from
`data_services`. weewx-sunsynk writes the same `solar_data.json`, including the
`alltime`, `today_peak` and `today_pv_peak` blocks (see
[json-format.md](json-format.md)), so the two must not run together.

## Battery mode control

The optional `[[Control]]` subsection (off by default) adds a Battery mode
control in Home Assistant. It is the only part of the extension that writes to
the inverter. See **[control.md](control.md)**.

## EV charger data

The optional `[[EV]]` subsection (off by default, needs `[[MQTT]]`) takes EV
charger readings from MQTT and can split the load into house and car:

| Option | Default | Meaning |
|---|---|---|
| `enable` | `false` | turn the EV feed on |
| `topic` | `<prefix>/ev/state` | MQTT topic to listen on |
| `stale_after` | `180` | seconds without a message before falling back to the inverter's figures |
| `load_includes_ev` | `false` | `true` if the inverter's load includes the car (CT before the split) |

See **[ev.md](ev.md)**.

## MQTT and Home Assistant

The `[[MQTT]]` subsection publishes every reading to an MQTT broker and,
with `ha_discovery = true`, makes the inverter appear in Home Assistant as a
device with 43 entities. It needs `paho-mqtt` in WeeWX's Python environment.
If paho-mqtt is missing, WeeWX logs an error and carries on without MQTT. Full details are in
**[home-assistant.md](home-assistant.md)**.

## Service registration

The installer adds the service to `data_services`:

```ini
[Engine]
    [[Services]]
        data_services = user.sunsynk_modbus.SunsynkModbusService
```

If you already have other data services, keep them; the list is comma-separated.

## LOOP packets and units

With `update_loop = true`, every LOOP packet gets the latest readings (see
[registers.md](registers.md) for the field list), provided the data is
fresh. Text fields (`device_mode`, `work_mode`) and true/false flags
(`grid_connected`, `problem`) are not added, because WeeWX packets hold
numbers only.

The extension registers WeeWX unit groups so reports label and convert
values properly:

| Unit group | Fields |
|---|---|
| `group_power` (W) | all `*_power` fields |
| `group_volt` (V) | `*_voltage` |
| `group_amp` (A) | `*_current` |
| `group_frequency` (Hz) | `grid_frequency` |
| `group_percent` (%) | `battery_soc` |
| `group_temperature` | `battery_temperature`, `dc_temperature`, `ac_temperature`, converted to the packet's unit system (°F in a US-unit database) |

**Energy fields (`*_today` and the lifetime `*_total`) are stored as raw kWh with no unit group**,
because WeeWX's `group_energy` uses watt-hours. Format them yourself in
templates, e.g. `$current.pv_energy_today.raw kWh`.

## Saving readings to the database

WeeWX only archives fields that have a column in the database. Add the ones
you want (WeeWX 5):

```bash
weectl database add-column pv_power --type REAL
weectl database add-column battery_soc --type REAL
weectl database add-column pv_energy_today --type REAL
weectl database add-column grid_import_today --type REAL
weectl database add-column grid_export_today --type REAL
weectl database add-column battery_charge_today --type REAL
weectl database add-column battery_discharge_today --type REAL
weectl database add-column load_energy_today --type REAL
weectl database add-column load_power --type REAL
weectl database add-column grid_power --type REAL
weectl database add-column battery_power --type REAL
weectl database add-column pv_energy_total --type REAL
weectl database add-column grid_import_total --type REAL
weectl database add-column grid_export_total --type REAL
```

Stop WeeWX first and back up the database. The database must already exist,
so run WeeWX at least once before adding columns.

### Accumulators

An archive record is built from all LOOP packets in the interval. By default
WeeWX **averages** them. That's right for power, but wrong for running
counters such as `pv_energy_today`. The installer sets these to keep the
**last** value instead (the lifetime `*_total` counters too):

```ini
[Accumulator]
    [[pv_energy_today]]
        extractor = last
    [[grid_import_today]]
        extractor = last
    ...
    [[battery_soc]]
        extractor = last
```

## Using values in templates

Once a field is archived, the usual tags work:

```
PV now:            $current.pv_power
Battery:           $current.battery_soc
PV energy today:   $day.pv_energy_today.max.raw kWh
Max PV today:      $day.pv_power.max at $day.pv_power.maxtime
```

Use `.max` for the daily total of a `*_today` counter: it climbs through the
day and resets at midnight.

## Running the module on its own

The module can be run without WeeWX to test the connection:

```bash
python3 ~/weewx-data/bin/user/sunsynk_modbus.py --port /dev/ttyUSB0 --once
python3 ~/weewx-data/bin/user/sunsynk_modbus.py --port /dev/ttyUSB0 --json /tmp/solar_data.json
```

Stop WeeWX first: only one program can use the serial port.
