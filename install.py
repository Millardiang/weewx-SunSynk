#
#    Installer for weewx-sunsynk
#
#    Copyright (c) 2026  Ian G Millard
#    Distributed under the terms of the GNU General Public License v3.
#
"""Install with:  weectl extension install weewx-sunsynk.zip"""

from weecfg.extension import ExtensionInstaller

VERSION = "1.0.0"

# Daily energy counters reset at midnight on the inverter; when WeeWX builds an
# archive record from LOOP packets it should keep the latest value, not average.
ENERGY_FIELDS = (
    "pv_energy_today", "grid_import_today", "grid_export_today",
    "battery_charge_today", "battery_discharge_today", "load_energy_today",
)


def loader():
    return SunsynkInstaller()


class SunsynkInstaller(ExtensionInstaller):
    def __init__(self):
        accumulator = {f: {"extractor": "last"} for f in ENERGY_FIELDS}
        accumulator["battery_soc"] = {"extractor": "last"}
        super(SunsynkInstaller, self).__init__(
            version=VERSION,
            name="sunsynk",
            description="Sunsynk/Deye single-phase inverter over Modbus RS485: "
                        "LOOP data plus a Solar Assistant-compatible solar_data.json",
            author="Ian G Millard",
            author_email="ianmillard@icloud.com",
            data_services="user.sunsynk_modbus.SunsynkModbusService",
            config={
                "SunsynkModbus": {
                    "enable": "true",
                    "port": "/dev/ttyUSB0",
                    "modbus_id": "1",
                    "baudrate": "9600",
                    "timeout": "3",
                    "poll_interval": "10",
                    "stale_after": "60",
                    "update_loop": "true",
                },
                "Accumulator": accumulator,
            },
            files=[("bin/user", ["bin/user/sunsynk_modbus.py"])],
        )
