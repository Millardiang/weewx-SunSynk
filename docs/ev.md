# EV charger data

weewx-sunsynk can take readings from an EV charger, sent over MQTT (normally by
Home Assistant), and use them in three places:

* `solar_data.json` gets an `ev` block (for a DivumWX card or any other page)
* WeeWX LOOP packets get `ev_power` (W) and `ev_session_energy` (kWh)
* optionally, the house load is split into house and car (below)

It needs `[[MQTT]]` enabled. It reads nothing from the inverter that it did not
read before and writes nothing to it.

## Why the load needs splitting

On many installs the CT clamp sits on the meter tails, *before* the supply is
split (for example by a Henley block) between the inverter and the EV charger.
The inverter then counts the car inside its load figure, and has no way of
telling the two apart: its own non-essential reading stays at 0 W while the car
pulls 7 kW.

With `load_includes_ev = true`, and only while live EV data is arriving:

| Field (native names) | Without EV data | With EV data |
|---|---|---|
| `load_power` (total) | inverter load | inverter load (unchanged) |
| `load_power_non_essential` | inverter's own figure | EV power |
| `load_power_essential` | inverter's own figure | inverter load − EV power |

EV power is capped at the inverter's load, so the house figure never goes
negative when the two readings are a few seconds apart.

With `field_names = solar_assistant` the same values appear under the Solar
Assistant names (`load_power` = grid-side circuit = the car,
`load_power_non_essential` = total), so DivumWX's Inverter and Non-Essential
boxes show house and car.

If your charger is on the inverter's own non-essential output, or the CT does not
see the car, leave `load_includes_ev = false`: you still get the `ev` block and
the `ev_*` fields.

## Fail-safe

The EV data is used only while it is fresh. If no message arrives for
`stale_after` seconds (default 180), weewx-sunsynk drops the `ev_*` fields, goes
back to the inverter's own load figures, and marks the `ev` block
`"connected": false`. Retained MQTT messages are ignored, so an old reading left
on the broker is never mistaken for a live one. Bad messages are logged and
ignored.

## 1. Configure weewx-sunsynk

In `weewx.conf`, inside `[SunsynkModbus]`, after `[[Control]]`:

```ini
    [[EV]]
        enable = true
        # topic = sunsynk/ev/state      # default: <MQTT prefix>/ev/state
        stale_after = 180               # seconds without a message before falling back
        load_includes_ev = true         # CT sees the car: split the load
```

Restart WeeWX. The log shows:

```
ev: ENABLED, listening on sunsynk/ev/state (load_includes_ev=True, stale after 180s)
```

and, once Home Assistant starts sending:

```
ev: first EV data received on sunsynk/ev/state
```

## 2. Send the data from Home Assistant

Use [`examples/ha-automation-ev-publish.yaml`](../examples/ha-automation-ev-publish.yaml).
It is written for a Hypervolt Home 2.0 with the Hypervolt integration: change the
entity ids under `variables` for your own charger. It publishes whenever the
readings change and every minute.

## Message format

One JSON object on the topic, not retained. Every key is optional:

```json
{"charging": true, "power": 7235, "session_energy": 12.345,
 "current": 31.2, "voltage": 242,
 "cars": [{"name": "Kia Niro EV", "soc": 64, "range": 210}]}
```

| Key | Meaning |
|---|---|
| `charging` | true while the charger is delivering power |
| `power` | W (sent as 0 when not charging) |
| `session_energy` | kWh delivered this session |
| `current`, `voltage` | A, V |
| `cars` | up to 4 objects with any of `name`, `soc`, `range`, `plugged`, `charging`, `target_soc`, `ready_by` (simple values only) |

To test by hand:

```bash
mosquitto_pub -h 192.168.x.x -u sunsynk -P '...' -t sunsynk/ev/state \
  -m '{"charging":true,"power":7000,"session_energy":1.5}'
```

## In solar_data.json

```json
"ev": {
  "charging": true,
  "power": 7235.0,
  "session_energy": 12.345,
  "current": 31.2,
  "voltage": 242.0,
  "cars": [],
  "last_updated": "2026-12-08T23:41:10+00:00",
  "connected": true
}
```

`ev` is `null` until the first message after a restart.

## Keeping the EV values in a database

`ev_power` and `ev_session_energy` go into every LOOP packet. WeeWX stores them
only if the database has columns of those names. For the DivumWX extras database,
for example:

```bash
weectl database add-column ev_power --binding=divumwx_extras_binding
weectl database add-column ev_session_energy --binding=divumwx_extras_binding
```

The installer sets `ev_session_energy` to archive its last value, not an average.
