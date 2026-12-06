#
#    Copyright (c) 2026  Ian G Millard <ianmillard@icloud.com>
#
#    This program is free software: you can redistribute it and/or modify it
#    under the terms of the GNU General Public License as published by the Free
#    Software Foundation, either version 3 of the License, or (at your option)
#    any later version. See the file LICENSE for details.
#
"""
weewx-sunsynk: read a Sunsynk / Deye single-phase hybrid inverter over
Modbus RTU (RS485) from inside WeeWX.

A background thread polls the inverter every ``poll_interval`` seconds and

  * writes ``solar_data.json`` in the layout produced by Solar Assistant, so
    skins written for Solar Assistant (e.g. DivumWX) work unchanged, and
  * optionally adds the readings to WeeWX LOOP packets, so any database
    columns with matching names (``pv_power``, ``pv_energy_today``, ...) are
    filled in automatically.

Configuration (weewx.conf)::

    [SunsynkModbus]
        enable = true
        port = /dev/ttyUSB0          # tip: use a /dev/serial/by-id/... path
        modbus_id = 1
        baudrate = 9600
        timeout = 3
        poll_interval = 10           # seconds between inverter reads
        stale_after = 60             # seconds without a good read => connected=false
        json_path = /var/www/html/divumwx/jsondata/solar_data.json
        update_loop = true
        # loop_fields = pv_power, battery_soc, pv_energy_today   # default: all

    [Engine]
        [[Services]]
            data_services = ..., user.sunsynk_modbus.SunsynkModbusService

See README.md for the full documentation:
https://github.com/Millardiang/weewx-sunsynk
"""
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime

from pymodbus.client import ModbusSerialClient

try:
    import weewx
    import weewx.units
    from weewx.engine import StdService
except ImportError:  # allows standalone testing without WeeWX
    weewx = None
    StdService = object

VERSION = "1.0.0"
log = logging.getLogger(__name__)


# ============================================================ Register map ==
#
# Single-phase Sunsynk / Deye hybrid (SUN-xK-SG0xLP1 family), holding
# registers, function code 3. Three-phase models use a different map.

def s16(v):
    """Unsigned 16-bit register value -> signed int."""
    return v - 65536 if v > 32767 else v


def temp(v):
    """Inverter temperature encoding: (raw - 1000) / 10 degC."""
    return round((v - 1000) / 10, 1)


# Blocks of registers read on every poll: (start, count)
REGISTER_BLOCKS = ((59, 61), (150, 50), (244, 1))

RUNNING_STATE = {0: "Standby", 1: "Self-test", 2: "Normal", 3: "Alarm", 4: "Fault"}
WORK_MODE = {0: "Selling first", 1: "Zero export to load", 2: "Zero export to CT"}


def decode(r):
    """Turn a {register: raw_value} dict into named readings.

    Units: W, V, A, Hz, degC, kWh, %.
    Signs: grid_power + import / - export; battery_power + discharge / - charge.
    """
    essential = s16(r[178])
    # Non-essential (grid-side) load: what the CT sees minus what the inverter's
    # grid port is doing. Derived, not a native register.
    non_essential = max(0, s16(r[172]) - s16(r[167]))
    return {
        "pv1_power":                r[186],
        "pv2_power":                r[187],
        "pv_power":                 r[186] + r[187],
        "pv1_voltage":              r[109] / 10,
        "pv1_current":              r[110] / 10,
        "pv2_voltage":              r[111] / 10,
        "pv2_current":              r[112] / 10,
        "grid_power":               s16(r[169]),
        "grid_ct_power":            s16(r[172]),
        "grid_ld_power":            s16(r[167]),
        "grid_voltage":             r[150] / 10,
        "grid_frequency":           r[79] / 100,
        "inverter_power":           s16(r[175]),
        "load_power_essential":     essential,
        "load_power_non_essential": non_essential,
        "load_power":               essential + non_essential,
        "battery_soc":              r[184],
        "battery_voltage":          r[183] / 100,
        "battery_current":          s16(r[191]) / 100,
        "battery_power":            s16(r[190]),
        "battery_temperature":      temp(r[182]),
        "dc_temperature":           temp(r[90]),
        "ac_temperature":           temp(r[91]),
        "pv_energy_today":          r[108] / 10,
        "grid_import_today":        r[76] / 10,
        "grid_export_today":        r[77] / 10,
        "battery_charge_today":     r[70] / 10,
        "battery_discharge_today":  r[71] / 10,
        "load_energy_today":        r[84] / 10,
        "running_state":            r[59],
        "device_mode":              RUNNING_STATE.get(r[59], "Unknown (%d)" % r[59]),
        "work_mode_code":           r[244],
        "work_mode":                WORK_MODE.get(r[244], "Unknown (%d)" % r[244]),
    }


# WeeWX unit groups. Only groups whose unit is the same in every WeeWX unit
# system are registered, plus temperatures (converted per packet). Energy
# fields stay unregistered raw kWh (WeeWX's group_energy is watt-hours).
OBS_GROUPS = {
    "group_power": ("pv1_power", "pv2_power", "pv_power", "grid_power", "grid_ct_power",
                    "grid_ld_power", "inverter_power", "load_power_essential",
                    "load_power_non_essential", "load_power", "battery_power"),
    "group_volt": ("pv1_voltage", "pv2_voltage", "grid_voltage", "battery_voltage"),
    "group_amp": ("pv1_current", "pv2_current", "battery_current"),
    "group_frequency": ("grid_frequency",),
    "group_percent": ("battery_soc",),
    "group_temperature": ("battery_temperature", "dc_temperature", "ac_temperature"),
}
TEMPERATURE_FIELDS = OBS_GROUPS["group_temperature"]


# ======================================================== Modbus transport ==

def read_block(client, start, count, unit):
    """Read holding registers, coping with pymodbus 3.x keyword changes."""
    for kw in ("device_id", "slave", "unit"):
        try:
            rr = client.read_holding_registers(address=start, count=count, **{kw: unit})
            break
        except TypeError:
            continue
    else:
        raise RuntimeError("unsupported pymodbus version")
    if rr.isError():
        raise IOError("Modbus error reading %d-%d: %s" % (start, start + count - 1, rr))
    return {start + i: v for i, v in enumerate(rr.registers)}


def read_serial_number(client, unit):
    r = read_block(client, 0, 10, unit)
    chars = []
    for a in range(3, 8):
        chars += [chr(r[a] >> 8), chr(r[a] & 0xFF)]
    return "".join(c for c in chars if c.isprintable()).strip()


def read_inverter(client, unit):
    r = {}
    for start, count in REGISTER_BLOCKS:
        r.update(read_block(client, start, count, unit))
        time.sleep(0.1)
    return decode(r)


# ================================================== Solar Assistant layout ==

SA = "solar_assistant"
TOPIC_MAP = {
    "pv_power":                 SA + "/inverter_1/pv_power",
    "pv1_power":                SA + "/inverter_1/pv_power_1",
    "pv2_power":                SA + "/inverter_1/pv_power_2",
    "pv1_voltage":              SA + "/inverter_1/pv_voltage_1",
    "pv1_current":              SA + "/inverter_1/pv_current_1",
    "pv2_voltage":              SA + "/inverter_1/pv_voltage_2",
    "pv2_current":              SA + "/inverter_1/pv_current_2",
    "grid_power":               SA + "/inverter_1/grid_power",
    "grid_ct_power":            SA + "/inverter_1/grid_power_ct",
    "grid_voltage":             SA + "/inverter_1/grid_voltage",
    "grid_frequency":           SA + "/inverter_1/grid_frequency",
    "load_power_essential":     SA + "/inverter_1/load_power_essential",
    "load_power_non_essential": SA + "/inverter_1/load_power_non-essential",
    "load_power":               SA + "/inverter_1/load_power",
    "inverter_power":           SA + "/inverter_1/inverter_power",
    "battery_voltage":          SA + "/inverter_1/battery_voltage",
    "battery_current":          SA + "/inverter_1/battery_current",
    "dc_temperature":           SA + "/inverter_1/temperature",
    "ac_temperature":           SA + "/inverter_1/ac_temperature",
    "device_mode":              SA + "/inverter_1/device_mode",
    "work_mode":                SA + "/inverter_1/work_mode",
    "battery_power":            SA + "/total/battery_power",
    "battery_soc":              SA + "/total/battery_state_of_charge",
    "battery_temperature":      SA + "/total/battery_temperature",
    "battery_charge_today":     SA + "/total/battery_energy_in",
    "battery_discharge_today":  SA + "/total/battery_energy_out",
    "grid_import_today":        SA + "/total/grid_energy_in",
    "grid_export_today":        SA + "/total/grid_energy_out",
    "load_energy_today":        SA + "/total/load_energy",
    "pv_energy_today":          SA + "/total/pv_energy",
}


def iso(ts):
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def atomic_write_json(path, doc):
    """Write JSON so readers never see a half-written file."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".solar_data.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f, indent=2)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ================================================================== Poller ==

class SunsynkPoller(object):
    """Polls the inverter in a background thread and maintains the JSON file."""

    def __init__(self, port="/dev/ttyUSB0", modbus_id=1, baudrate=9600,
                 poll_interval=10, stale_after=60, json_path="solar_data.json",
                 timeout=3):
        self.port = port
        self.modbus_id = int(modbus_id)
        self.poll_interval = float(poll_interval)
        self.stale_after = float(stale_after)
        self.json_path = json_path
        self.client = ModbusSerialClient(port=port, baudrate=int(baudrate), parity="N",
                                         stopbits=1, bytesize=8, timeout=float(timeout))
        self.lock = threading.Lock()
        self.latest = {}
        self.last_good = 0.0
        self.serial = None
        self.reads_ok = 0
        self.reads_total = 0
        self.failures = 0
        self.last_connected = None
        self.running = False
        self.thread = None

    def is_connected(self, now=None):
        return bool(self.last_good) and ((now or time.time()) - self.last_good) <= self.stale_after

    def fresh_readings(self):
        """Latest numeric readings, or {} if the data is stale."""
        with self.lock:
            if not self.is_connected():
                return {}
            return {k: v for k, v in self.latest.items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)}

    def build_document(self):
        with self.lock:
            values = dict(self.latest)
            connected = self.is_connected()
            ts = self.last_good or time.time()
            total, ok, serial = self.reads_total, self.reads_ok, self.serial
        stamp = iso(ts)
        data = {topic + "/state": {"value": values[f], "timestamp": stamp}
                for f, topic in TOPIC_MAP.items() if f in values}
        return {
            "last_updated": stamp,
            "connected": connected,
            "message_count": total,      # read attempts
            "packet_count": ok,          # successful reads
            "unique_topics": len(data),
            "serial": serial,
            "source": "weewx-sunsynk %s %s id %d" % (VERSION, self.port, self.modbus_id),
            "data": data,
        }

    def poll_once(self):
        self.reads_total += 1
        try:
            if not self.client.connected and not self.client.connect():
                raise IOError("cannot open %s" % self.port)
            if self.serial is None:
                self.serial = read_serial_number(self.client, self.modbus_id)
                log.info("inverter serial %s on %s id %d", self.serial, self.port, self.modbus_id)
            data = read_inverter(self.client, self.modbus_id)
            with self.lock:
                self.latest = data
                self.last_good = time.time()
                self.reads_ok += 1
            if self.failures:
                log.info("inverter reads recovered after %d failures", self.failures)
            self.failures = 0
        except Exception as e:
            self.failures += 1
            if self.failures <= 3 or self.failures % 30 == 0:
                log.warning("inverter read failed (%d in a row): %s", self.failures, e)
            if self.failures >= 3:
                self.client.close()  # fresh serial connection next time

        connected = self.is_connected()
        if connected != self.last_connected:
            log.info("inverter data %s", "online" if connected else "STALE/offline")
            self.last_connected = connected
        if self.json_path:
            try:
                atomic_write_json(self.json_path, self.build_document())
            except Exception as e:
                log.error("failed writing %s: %s", self.json_path, e)

    def _run(self):
        while self.running:
            started = time.time()
            self.poll_once()
            delay = self.poll_interval - (time.time() - started)
            while self.running and delay > 0:
                time.sleep(min(delay, 0.5))
                delay -= 0.5

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, name="sunsynk-modbus", daemon=True)
        self.thread.start()
        log.info("polling %s every %ss, writing %s", self.port, self.poll_interval,
                 self.json_path or "(no JSON file)")

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=self.poll_interval + 15)
        self.client.close()


# =========================================================== WeeWX service ==

def to_bool(v, default=True):
    if v is None:
        return default
    return str(v).strip().lower() in ("true", "1", "yes", "on")


def to_list(v):
    if v is None or v == "":
        return None
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v).split(",") if x.strip()]


class SunsynkModbusService(StdService):
    """WeeWX data service for Sunsynk / Deye single-phase inverters."""

    def __init__(self, engine, config_dict):
        super(SunsynkModbusService, self).__init__(engine, config_dict)
        c = config_dict.get("SunsynkModbus", {})
        if not to_bool(c.get("enable"), True):
            log.info("weewx-sunsynk disabled")
            return

        json_path = c.get("json_path")
        if json_path is None:
            root = config_dict.get("WEEWX_ROOT", "")
            html = config_dict.get("StdReport", {}).get("HTML_ROOT", "public_html")
            json_path = os.path.join(root, html, "jsondata", "solar_data.json")
        elif json_path.strip().lower() in ("", "none", "off"):
            json_path = None

        for group, fields in OBS_GROUPS.items():
            for f in fields:
                weewx.units.obs_group_dict.setdefault(f, group)

        self.loop_fields = to_list(c.get("loop_fields"))
        self.poller = SunsynkPoller(
            port=c.get("port", "/dev/ttyUSB0"),
            modbus_id=int(c.get("modbus_id", 1)),
            baudrate=int(c.get("baudrate", 9600)),
            poll_interval=float(c.get("poll_interval", 10)),
            stale_after=float(c.get("stale_after", 60)),
            json_path=json_path,
            timeout=float(c.get("timeout", 3)),
        )
        self.poller.start()
        if to_bool(c.get("update_loop"), True):
            self.bind(weewx.NEW_LOOP_PACKET, self.new_loop_packet)
        log.info("weewx-sunsynk %s started", VERSION)

    def new_loop_packet(self, event):
        packet = event.packet
        readings = self.poller.fresh_readings()
        if self.loop_fields is not None:
            readings = {k: v for k, v in readings.items() if k in self.loop_fields}
        target = packet.get("usUnits")
        for k, v in readings.items():
            if k in TEMPERATURE_FIELDS and target is not None:
                v = round(weewx.units.convertStd((v, "degree_C", "group_temperature"), target)[0], 2)
            packet.setdefault(k, v)

    def shutDown(self):
        if hasattr(self, "poller"):
            self.poller.stop()


# ============================================================== standalone ==

if __name__ == "__main__":
    import argparse
    import signal

    ap = argparse.ArgumentParser(
        description="weewx-sunsynk: test the inverter connection without WeeWX")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--id", type=int, default=1, help="Modbus ID (default 1)")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--interval", type=float, default=10)
    ap.add_argument("--json", default=None, help="also write solar_data.json here")
    ap.add_argument("--once", action="store_true", help="read once, print, exit")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    p = SunsynkPoller(a.port, a.id, a.baud, a.interval, 60, a.json)
    if a.once:
        p.poll_once()
        if not p.latest:
            raise SystemExit("no data read - see the log above")
        print("serial: %s" % p.serial)
        for k, v in p.latest.items():
            print("  %-26s %s" % (k, v))
        p.client.close()
        raise SystemExit(0)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    p.start()
    stop.wait()
    p.stop()
