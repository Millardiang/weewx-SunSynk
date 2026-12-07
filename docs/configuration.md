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
| `loop_fields` | all numeric fields | Comma-separated list to limit which readings go into LOOP packets. |

Polling runs in its own thread, so a slow or absent inverter never delays
WeeWX's own loop.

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
