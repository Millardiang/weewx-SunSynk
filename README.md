# weewx-sunsynk

A [WeeWX](https://weewx.com) extension that reads a **Sunsynk / Deye
single-phase hybrid inverter** directly over its **RS485 Modbus** port.
It is read-only unless you enable the optional Battery mode control. It
needs no cloud account, WiFi dongle, MQTT broker or Solar Assistant.

It does three things:

1. **Writes `solar_data.json`** in the same layout that
   [Solar Assistant](https://solar-assistant.io) produces, so skins and pages
   built for Solar Assistant data (for example
   [DivumWX](https://github.com/Millardiang/weewx-divumwx)) work unchanged.
2. **Adds the readings to WeeWX LOOP packets**, so PV power, battery state
   of charge, daily energy totals and so on can be archived, graphed and used
   in any skin like any other WeeWX observation.
3. **Optionally publishes to MQTT with Home Assistant auto-discovery**: the
   inverter appears in Home Assistant as a device with 43 entities, ready for
   the Energy dashboard, with no YAML.

```
 Inverter ──RS485──▶ USB adapter ──▶ WeeWX + weewx-sunsynk ──▶ solar_data.json ──▶ skin / web page
                                                        ├──▶ LOOP packets ──▶ database / reports
                                                        └──▶ MQTT ──▶ Home Assistant (optional)
```

## Features

* Direct Modbus RTU over RS485: read-only, never writes to the inverter
* 40+ readings: PV strings, grid (with separate import/export), load
  (essential/non-essential), battery, temperatures, daily **and lifetime**
  energy totals, grid-connected and problem flags, running state, work mode
* Drop-in Solar Assistant–compatible JSON, written atomically every poll,
  reproducing Solar Assistant's own load and battery conventions, plus the
  `alltime` / `today_peak` / `today_pv_peak` blocks DivumWX's cards use
* `field_names = solar_assistant`: a seamless replacement for DivumWX's Solar
  Assistant MQTT service, writing to the same database columns
* Health tracking: `connected: false` when the inverter stops answering,
  with automatic recovery and reconnection
* Polls in its own thread, so a missing inverter never blocks WeeWX
* Proper WeeWX unit groups (W, V, A, Hz, %, temperature conversion)
* Optional MQTT with Home Assistant discovery: one device, 41 sensors and
  2 binary sensors, which go *unavailable* when the inverter stops answering
* Optional **Battery mode** control in Home Assistant (Normal / Hold / Hold +
  grid charge), e.g. to stop the battery feeding an EV. Off by default, with
  an allow-list, saved originals, read-back checks and automatic revert. See
  [docs/control.md](docs/control.md).
* Optional **EV charger data** from Home Assistant: an `ev` block in
  `solar_data.json`, `ev_power` in WeeWX, and house / car load split when the CT
  sees the car. See [docs/ev.md](docs/ev.md).
* Installs with `weectl extension install`

## Requirements

* WeeWX 5.x (4.x should work but is untested)
* Python 3.9+
* `pymodbus` 3.x and `pyserial`, installed in WeeWX's Python environment
* Optional, for MQTT / Home Assistant: `paho-mqtt`
* USB-RS485 adapter and a cable wired for Sunsynk/Deye. See
  **[docs/hardware.md](docs/hardware.md)**.
* A single-phase Sunsynk / Deye hybrid inverter (three-phase is not supported)

## Installation

### 1. Wire it up

Connect the adapter to the inverter's RS485 port and set the inverter's
Modbus ID to 1. Full details are in [docs/hardware.md](docs/hardware.md).

### 2. Install the Python dependencies

Install into the same Python that runs WeeWX:

```bash
# pip / venv install of WeeWX
source ~/weewx-venv/bin/activate
pip install "pymodbus>=3.0" pyserial

# Debian/apt install of WeeWX
sudo pip3 install --break-system-packages "pymodbus>=3.0" pyserial
```

### 3. Give WeeWX access to the serial port

```bash
ps -o user= -C weewxd                 # which user runs WeeWX?
sudo usermod -aG dialout <that-user>
```

### 4. Test the connection (WeeWX stopped)

```bash
python3 bin/user/sunsynk_modbus.py --port /dev/ttyUSB0 --once
```

You should see the inverter serial number followed by live readings.

### 5. Install the extension

```bash
weectl extension install https://github.com/Millardiang/weewx-sunsynk/archive/refs/heads/main.zip
# or from a downloaded zip / unpacked folder:
weectl extension install weewx-sunsynk.zip
```

Then edit the new `[SunsynkModbus]` section of `weewx.conf`. At minimum,
check `port`, and set `json_path` if your skin expects the file somewhere
other than `HTML_ROOT/jsondata/solar_data.json`:

```ini
[SunsynkModbus]
    port = /dev/serial/by-id/usb-FTDI_FT232R_USB_UART_XXXXXXXX-if00-port0
    modbus_id = 1
    json_path = /var/www/html/divumwx/jsondata/solar_data.json
```

Restart WeeWX:

```bash
sudo systemctl restart weewx
```

and check the log for `inverter data online`.

### Manual installation

1. Copy `bin/user/sunsynk_modbus.py` to WeeWX's user directory
   (`~/weewx-data/bin/user/` for pip installs, `/etc/weewx/bin/user/` for
   Debian packages).
2. Add the `[SunsynkModbus]` section from
   [examples/weewx.conf.example](examples/weewx.conf.example) to `weewx.conf`.
3. Append `user.sunsynk_modbus.SunsynkModbusService` to
   `[Engine] [[Services]] data_services`.
4. Restart WeeWX.

## Documentation

| Document | Contents |
|---|---|
| [docs/hardware.md](docs/hardware.md) | Adapter, cable pinout, inverter port and settings, permissions |
| [docs/configuration.md](docs/configuration.md) | All options, LOOP packets, units, database columns, templates |
| [docs/home-assistant.md](docs/home-assistant.md) | MQTT and Home Assistant auto-discovery, entities, Energy dashboard, automations |
| [docs/control.md](docs/control.md) | Optional Battery mode control, safety design, EV / Intelligent Octopus Go automation |
| [docs/ev.md](docs/ev.md) | Optional EV charger data, house / car load split, Home Assistant publish automation |
| [docs/json-format.md](docs/json-format.md) | `solar_data.json` structure and topic list, with PHP/JS/Python examples |
| [docs/registers.md](docs/registers.md) | Modbus register map, scaling and sign conventions |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems and fixes |

## Uninstall

```bash
weectl extension uninstall sunsynk
```

## Related

A standalone version that doesn't need WeeWX (command-line tool and systemd
service, writing the same JSON and optionally publishing to MQTT with Home
Assistant discovery) is
available as [**sunsynk-modbus**](https://github.com/Millardiang/sunsynk-modbus).

## Credits

* Register map: community work in [kellerza/sunsynk](https://github.com/kellerza/sunsynk)
  and [powerforum.co.za](https://powerforum.co.za/)
* Wiring and inverter settings: [Solar Assistant help pages](https://solar-assistant.io/help)
* JSON layout follows Solar Assistant's MQTT topic naming so existing skins keep working.
  This project is not affiliated with Solar Assistant, Sunsynk or Deye.

## Author

Ian G Millard ([@Millardiang](https://github.com/Millardiang)), ianmillard@icloud.com

Bug reports and suggestions: https://github.com/Millardiang/weewx-sunsynk/issues

## Licence

Copyright © 2026 Ian G Millard. GNU General Public License v3.0. See [LICENSE](LICENSE).
