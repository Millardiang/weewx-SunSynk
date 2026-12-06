# Troubleshooting

Start with the log. WeeWX 5 logs to syslog, which you can follow with:

```bash
sudo journalctl -u weewx -f          # systemd installs
tail -f /var/log/syslog | grep weewx # syslog installs
```

A healthy start looks like:

```
INFO user.sunsynk_modbus: polling /dev/ttyUSB0 every 10.0s, writing .../jsondata/solar_data.json
INFO user.sunsynk_modbus: weewx-sunsynk 1.0.0 started
INFO user.sunsynk_modbus: inverter serial 2207123456 on /dev/ttyUSB0 id 1
INFO user.sunsynk_modbus: inverter data online
```

## Connection problems

**`cannot open /dev/ttyUSB0` / `Permission denied`**
* Check the device exists: `ls /dev/ttyUSB* /dev/serial/by-id/`
* Find which user WeeWX runs as: `ps -o user= -C weewxd`
* Add that user to the port's group (usually `dialout`):
  `sudo usermod -aG dialout <user>`, then restart WeeWX.
* `usermod: user 'weewx' does not exist` means WeeWX runs as a different user
  (pip installs usually run as your own login). Use the name `ps` shows.

**`No response received after 3 retries`**
* Wrong Modbus ID: check *Advanced → Parallel → Modbus SN* on the inverter
  and set `modbus_id` to match. Try `0` and `1`.
* A and B swapped: swap the two data wires.
* Wrong port on the inverter, or another device (Solar Assistant, ESPHome)
  is still connected to the same RS485 bus.
* On a shared 2-in-1 BMS port, make sure the battery cable carries only
  the CAN pins.

**Lots of CRC errors**
* Set the inverter Modbus ID to `1` instead of `0`.
* Use twisted pair for A/B and connect GND (pin 3).
* On long cables, enable the adapter's 120 Ω termination.

## Data problems

**Values look absurd (65 000 W, 400 % SOC)**
Your model may use a different register map. Run

```bash
python3 bin/user/sunsynk_modbus.py --port /dev/ttyUSB0 --once
```

(with WeeWX stopped), compare with the inverter display, and open an issue
with the output. Three-phase inverters are not supported.

**`load_power_non_essential` is always 0**
This field is derived from the external CT. Without a CT, or with the CT
reversed, it reads 0.

**`work_mode` text doesn't match the inverter screen**
Register 244's meaning varies between firmware versions. The raw value is in
`work_mode_code`. Please report your inverter model, firmware and both values.

## JSON file problems

**File not created**
* Check the log for `failed writing`.
* The folder must be writable by the WeeWX user:
  `sudo chown <user> /var/www/html/divumwx/jsondata`
* `json_path = none` disables the file.

**`connected` is always false**
The inverter hasn't answered successfully within `stale_after` seconds. See
*Connection problems* above.

**Web page shows old data**
Browsers and proxies cache JSON. Fetch it with `cache: 'no-store'` (JS) or
add a query string such as `solar_data.json?t=...`.

## WeeWX problems

**Service doesn't start; `ModuleNotFoundError: pymodbus`**
pymodbus must be installed in the same Python environment WeeWX uses:
* pip install: `source ~/weewx-venv/bin/activate && pip install pymodbus pyserial`
* Debian package install: `sudo pip3 install --break-system-packages "pymodbus>=3.0" pyserial`.
  Distribution `python3-pymodbus` packages may be too old: version 3.0 or
  newer is required.

**Readings aren't in the database**
WeeWX only archives fields with a database column. See
[configuration.md](configuration.md#saving-readings-to-the-database).
