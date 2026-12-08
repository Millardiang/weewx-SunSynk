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
    filled in automatically, and
  * optionally publishes to MQTT with Home Assistant discovery, so the inverter
    appears in Home Assistant as a device with all its sensors (needs paho-mqtt).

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

        [[MQTT]]                     # optional: MQTT + Home Assistant discovery
            enable = false
            host = 192.168.1.20
            username = sunsynk
            password = secret
            ha_discovery = true

    [Engine]
        [[Services]]
            data_services = ..., user.sunsynk_modbus.SunsynkModbusService

See README.md for the full documentation:
https://github.com/Millardiang/weewx-sunsynk
"""
import json
import logging
import os
import re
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

VERSION = "1.5.0"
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


def u32(r, lo, hi):
    """32-bit unsigned value from two registers, low word first."""
    return r[lo] + (r[hi] << 16)


# Lifetime energy counters: 32-bit, low word first, 0.1 kWh
TOTAL_REGISTERS = {
    "pv_energy_total":          (96, 97),
    "grid_import_total":        (78, 80),
    "grid_export_total":        (81, 82),
    "battery_charge_total":     (72, 73),
    "battery_discharge_total":  (74, 75),
    "load_energy_total":        (85, 86),
}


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
    # Grid-side (non-essential) load, e.g. an EV charger wired before the inverter:
    # external CT total (172) minus the inverter's own grid-port power (169).
    non_essential = max(0, s16(r[172]) - s16(r[169]))
    grid = s16(r[169])
    d = {
        "pv1_power":                r[186],
        "pv2_power":                r[187],
        "pv_power":                 r[186] + r[187],
        "pv1_voltage":              r[109] / 10,
        "pv1_current":              r[110] / 10,
        "pv2_voltage":              r[111] / 10,
        "pv2_current":              r[112] / 10,
        "grid_power":               grid,
        "grid_import_power":        max(0, grid),
        "grid_export_power":        max(0, -grid),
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
        "grid_connected":           r[194] != 0,
        "problem":                  r[59] in (3, 4),   # Alarm or Fault
    }
    for name, (lo, hi) in TOTAL_REGISTERS.items():
        d[name] = round(u32(r, lo, hi) / 10, 1)
    return d


# WeeWX unit groups. Only groups whose unit is the same in every WeeWX unit
# system are registered, plus temperatures (converted per packet). Energy
# fields (*_today, *_total) stay unregistered raw kWh (group_energy is Wh).
OBS_GROUPS = {
    "group_power": ("pv1_power", "pv2_power", "pv_power", "grid_power", "grid_ct_power", "ev_power",
                    "grid_import_power", "grid_export_power",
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
# Our field -> the Solar Assistant topic that carried the same quantity.
# Solar Assistant's naming on Sunsynk/Deye is counter-intuitive, and skins
# built for it (e.g. DivumWX) rely on what it actually published:
#   load_power                -> the non-essential (grid-side) circuit
#   load_power_non-essential  -> the TOTAL of both circuits
#   battery_power / current   -> + charging / - discharging (inverter: the opposite)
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
    "load_power_non_essential": SA + "/inverter_1/load_power",
    "load_power":               SA + "/inverter_1/load_power_non-essential",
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


# Fields whose sign Solar Assistant reports the other way round
SA_NEGATE = ("battery_power", "battery_current")

# Our field -> the WeeWX field name the old Solar Assistant MQTT service used
# (and DivumWX's extras database stores), for field_names = solar_assistant.
# Same quantities and meanings as Solar Assistant (see TOPIC_MAP above).
SA_LOOP_NAMES = {
    "pv1_power":                "pv_power_1",
    "pv2_power":                "pv_power_2",
    "pv1_voltage":              "pv_voltage_1",
    "pv1_current":              "pv_current_1",
    "pv2_voltage":              "pv_voltage_2",
    "pv2_current":              "pv_current_2",
    "grid_ct_power":            "grid_power_ct",
    "grid_ld_power":            "grid_power_ld",
    "battery_temperature":      "battery_temp",
    "dc_temperature":           "inverter_temp",
    "load_power":               "load_power_non_essential",   # total
    "load_power_non_essential": "load_power",                 # grid-side circuit
}


def solar_assistant_value(field, value):
    if field in SA_NEGATE and isinstance(value, (int, float)) and not isinstance(value, bool):
        return -value if value else value   # avoid -0
    return value


def solar_assistant_fields(readings):
    """Readings renamed and re-signed as the old Solar Assistant service fed WeeWX.
    Fields it never had keep their own names."""
    out = {}
    for k, v in readings.items():
        out[SA_LOOP_NAMES.get(k, k)] = solar_assistant_value(k, v)
    return out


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


# ============================================ Home Assistant MQTT discovery ==

PROJECT_URL = "https://github.com/Millardiang/weewx-sunsynk"

# field: (friendly name, device_class, state_class, unit, precision, category)
#   category: None = main entity, "diagnostic" = shown under Diagnostics
P, E, M, TI = "power", "energy", "measurement", "total_increasing"
SENSORS = {
    # PV
    "pv_power":                 ("PV power", P, M, "W", 0, None),
    "pv1_power":                ("PV1 power", P, M, "W", 0, None),
    "pv2_power":                ("PV2 power", P, M, "W", 0, None),
    "pv1_voltage":              ("PV1 voltage", "voltage", M, "V", 1, "diagnostic"),
    "pv1_current":              ("PV1 current", "current", M, "A", 1, "diagnostic"),
    "pv2_voltage":              ("PV2 voltage", "voltage", M, "V", 1, "diagnostic"),
    "pv2_current":              ("PV2 current", "current", M, "A", 1, "diagnostic"),
    # Grid
    "grid_power":               ("Grid power", P, M, "W", 0, None),
    "grid_import_power":        ("Grid import power", P, M, "W", 0, None),
    "grid_export_power":        ("Grid export power", P, M, "W", 0, None),
    "grid_ct_power":            ("Grid CT power", P, M, "W", 0, "diagnostic"),
    "grid_ld_power":            ("Grid inverter-port power", P, M, "W", 0, "diagnostic"),
    "grid_voltage":             ("Grid voltage", "voltage", M, "V", 1, None),
    "grid_frequency":           ("Grid frequency", "frequency", M, "Hz", 2, None),
    # Load / inverter
    "load_power":               ("Load power", P, M, "W", 0, None),
    "load_power_essential":     ("Essential load power", P, M, "W", 0, None),
    "load_power_non_essential": ("Non-essential load power", P, M, "W", 0, None),
    "inverter_power":           ("Inverter power", P, M, "W", 0, None),
    # Battery
    "battery_soc":              ("Battery SOC", "battery", M, "%", 0, None),
    "battery_power":            ("Battery power", P, M, "W", 0, None),
    "battery_voltage":          ("Battery voltage", "voltage", M, "V", 2, None),
    "battery_current":          ("Battery current", "current", M, "A", 1, None),
    "battery_temperature":      ("Battery temperature", "temperature", M, "°C", 1, None),
    # Inverter temperatures
    "dc_temperature":           ("Inverter DC temperature", "temperature", M, "°C", 1, "diagnostic"),
    "ac_temperature":           ("Inverter AC temperature", "temperature", M, "°C", 1, "diagnostic"),
    # Energy today (reset at midnight)
    "pv_energy_today":          ("PV energy today", E, TI, "kWh", 1, None),
    "grid_import_today":        ("Grid import today", E, TI, "kWh", 1, None),
    "grid_export_today":        ("Grid export today", E, TI, "kWh", 1, None),
    "battery_charge_today":     ("Battery charge today", E, TI, "kWh", 1, None),
    "battery_discharge_today":  ("Battery discharge today", E, TI, "kWh", 1, None),
    "load_energy_today":        ("Load energy today", E, TI, "kWh", 1, None),
    # Lifetime totals (best for the Energy dashboard)
    "pv_energy_total":          ("PV energy total", E, TI, "kWh", 1, None),
    "grid_import_total":        ("Grid import total", E, TI, "kWh", 1, None),
    "grid_export_total":        ("Grid export total", E, TI, "kWh", 1, None),
    "battery_charge_total":     ("Battery charge total", E, TI, "kWh", 1, None),
    "battery_discharge_total":  ("Battery discharge total", E, TI, "kWh", 1, None),
    "load_energy_total":        ("Load energy total", E, TI, "kWh", 1, None),
    # Status
    "device_mode":              ("Device mode", None, None, None, None, None),
    "work_mode":                ("Work mode", None, None, None, None, None),
    "running_state":            ("Running state code", None, None, None, None, "diagnostic"),
    "work_mode_code":           ("Work mode code", None, None, None, None, "diagnostic"),
}

# field: (friendly name, device_class)
BINARY_SENSORS = {
    "grid_connected":           ("Grid connected", "connectivity"),
    "problem":                  ("Problem", "problem"),
}

ICONS = {
    "pv_power": "mdi:solar-power", "pv1_power": "mdi:solar-panel", "pv2_power": "mdi:solar-panel",
    "pv_energy_today": "mdi:solar-power-variant", "pv_energy_total": "mdi:solar-power-variant",
    "grid_power": "mdi:transmission-tower", "grid_import_power": "mdi:transmission-tower-import",
    "grid_export_power": "mdi:transmission-tower-export", "load_power": "mdi:home-lightning-bolt",
    "load_power_essential": "mdi:home-lightning-bolt", "load_power_non_essential": "mdi:home-export-outline",
    "inverter_power": "mdi:sine-wave", "device_mode": "mdi:state-machine", "work_mode": "mdi:cog",
}


def slug(text):
    return re.sub(r"[^a-z0-9_]+", "_", str(text).lower()).strip("_") or "sunsynk"


def node_id_for(serial):
    return "sunsynk_" + slug(serial or "unknown")


def components(serial, entity_prefix="sunsynk", fields=None):
    """{component_id: config} for every entity, for the device's "cmps" block."""
    node_id = node_id_for(serial)
    prefix = slug(entity_prefix)
    wanted = set(fields) if fields is not None else None
    cmps = {}

    for field, (name, dclass, sclass, unit, precision, category) in SENSORS.items():
        if wanted is not None and field not in wanted:
            continue
        cfg = {
            "p": "sensor",
            "name": name,
            "unique_id": "%s_%s" % (node_id, field),
            "default_entity_id": "sensor.%s_%s" % (prefix, field),
            "value_template": "{{ value_json.%s }}" % field,
        }
        if dclass:
            cfg["device_class"] = dclass
        if sclass:
            cfg["state_class"] = sclass
        if unit:
            cfg["unit_of_measurement"] = unit
        if precision is not None:
            cfg["suggested_display_precision"] = precision
        if category:
            cfg["entity_category"] = category
        if field in ICONS:
            cfg["icon"] = ICONS[field]
        cmps[field] = cfg

    for field, (name, dclass) in BINARY_SENSORS.items():
        if wanted is not None and field not in wanted:
            continue
        cmps[field] = {
            "p": "binary_sensor",
            "name": name,
            "unique_id": "%s_%s" % (node_id, field),
            "default_entity_id": "binary_sensor.%s_%s" % (prefix, field),
            "value_template": "{{ 'ON' if value_json.%s else 'OFF' }}" % field,
            "device_class": dclass,
        }
    return cmps


def device_discovery(serial, state_topic, status_topic, discovery_prefix="homeassistant",
                     device_name="Sunsynk Inverter", entity_prefix="sunsynk",
                     software="weewx-sunsynk", version=VERSION, url=PROJECT_URL,
                     fields=None, extra_components=None):
    """Return (topic, payload) for Home Assistant device-based discovery.

    One retained message describes the whole device:
        <discovery_prefix>/device/sunsynk_<serial>/config
    State topic and availability are shared by every component.
    """
    node_id = node_id_for(serial)
    payload = {
        "dev": {
            "identifiers": [node_id],
            "name": device_name,
            "manufacturer": "Sunsynk / Deye",
            "model": "Single-phase hybrid inverter",
            "serial_number": serial,
            "sw_version": "%s %s" % (software, version),
        },
        "o": {"name": software, "sw_version": version, "support_url": url},
        "state_topic": state_topic,
        "availability": [{"topic": status_topic,
                          "payload_available": "online",
                          "payload_not_available": "offline"}],
        "cmps": dict(components(serial, entity_prefix, fields), **(extra_components or {})),
    }
    return "%s/device/%s/config" % (discovery_prefix, node_id), payload


# --- migration from 1.1.0, which used one discovery topic per entity ---------

MIGRATE_PAYLOAD = '{"migrate_discovery": true}'


def legacy_topic_filter(serial, discovery_prefix="homeassistant"):
    """MQTT filter matching the old single-component topics for this inverter."""
    return "%s/+/%s/+/config" % (discovery_prefix, node_id_for(serial))


def is_legacy_topic(topic, serial, discovery_prefix="homeassistant"):
    parts = topic.split("/")
    return (len(parts) == 5 and parts[0] == discovery_prefix
            and parts[1] in ("sensor", "binary_sensor")
            and parts[2] == node_id_for(serial) and parts[4] == "config")


# ==================================================================== MQTT ==

class MqttPublisher(object):
    """Publishes readings to MQTT, with Home Assistant discovery.

    Topics (prefix defaults to "sunsynk"):
      <prefix>/state      JSON of all readings, after every good poll
      <prefix>/status     "online" / "offline", retained, with last-will
      homeassistant/device/sunsynk_<serial>/config
                          Home Assistant device discovery, retained (ha_discovery = true)
    """

    def __init__(self, host="localhost", port=1883, username=None, password=None,
                 prefix="sunsynk", client_id="weewx-sunsynk", tls=False, retain=False,
                 ha_discovery=True, discovery_prefix="homeassistant",
                 device_name="Sunsynk Inverter", entity_prefix=None):
        import paho.mqtt.client as mqtt  # ImportError handled by the caller
        self.host, self.port = host, int(port)
        self.prefix = prefix.rstrip("/")
        self.state_topic = self.prefix + "/state"
        self.status_topic = self.prefix + "/status"
        self.retain = retain
        self.ha_discovery = ha_discovery
        self.discovery_prefix = discovery_prefix.rstrip("/")
        self.device_name = device_name
        self.entity_prefix = entity_prefix or self.prefix.replace("/", "_")
        self._online = None
        self._discovery_needed = True
        self._serial = None
        self.control = None                         # BatteryControl, when enabled
        self.ev = None                              # EVFeed, when enabled
        self.command_topic = self.prefix + "/battery_mode/set"
        # migration of 1.1.0's per-entity discovery topics (done once per run)
        self._legacy_checked = False
        self._legacy_sub_at = None
        self._legacy_filter = None
        self._legacy_topics = set()
        try:
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        except AttributeError:  # paho-mqtt < 2.0
            self.client = mqtt.Client(client_id=client_id)
        if username:
            self.client.username_pw_set(username, password)
        if tls:
            self.client.tls_set()
        self.client.will_set(self.status_topic, "offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)

    def _on_connect(self, client, userdata, flags, rc, *args):
        log.info("MQTT connected to %s:%s", self.host, self.port)
        self._online = None
        self._discovery_needed = True
        if self.control:
            client.subscribe(self.command_topic, qos=1)
        if self.ev:
            client.subscribe(self.ev.topic, qos=0)
        if self.ha_discovery:
            client.subscribe(self.discovery_prefix + "/status", qos=1)
            if self._legacy_filter and not self._legacy_checked:
                client.subscribe(self._legacy_filter, qos=1)
                self._legacy_sub_at = time.time()

    def _on_message(self, client, userdata, msg):
        if self.ev and msg.topic == self.ev.topic:
            if msg.retain:
                return            # a retained message may be old; wait for a live one
            if msg.payload.strip():
                self.ev.update(msg.payload)
            return
        if self.control and msg.topic == self.command_topic:
            if not msg.payload.strip():
                pass                      # empty payload (e.g. a retained message being cleared)
            elif msg.retain:
                log.warning("control: ignoring a retained command on %s", msg.topic)
            else:
                self.control.request(msg.payload.decode(errors="replace"), "MQTT command")
            return
        if msg.topic == self.discovery_prefix + "/status" and msg.payload.strip() == b"online":
            log.info("Home Assistant came online; re-sending discovery")
            self._discovery_needed = True
        elif self._serial and is_legacy_topic(msg.topic, self._serial, self.discovery_prefix):
            body = msg.payload.decode(errors="replace").strip()
            if body and body != MIGRATE_PAYLOAD:
                self._legacy_topics.add(msg.topic)
            else:
                self._legacy_topics.discard(msg.topic)

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=60)
        self.client.loop_start()

    def send_discovery(self, serial):
        extra = None
        if self.control:
            node = node_id_for(serial)
            extra = {"battery_mode": {
                "p": "select",
                "name": "Battery mode",
                "unique_id": "%s_battery_mode" % node,
                "default_entity_id": "select.%s_battery_mode" % slug(self.entity_prefix),
                "command_topic": self.command_topic,
                "value_template": "{{ value_json.battery_mode }}",
                "options": list(MODES),
                "retain": False,
                "icon": "mdi:battery-lock",
            }}
        topic, payload = device_discovery(serial, self.state_topic, self.status_topic,
                                          self.discovery_prefix, self.device_name,
                                          self.entity_prefix, extra_components=extra)
        self.client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=True)
        log.info("published Home Assistant device discovery (%d entities) to %s",
                 len(payload["cmps"]), topic)

    def _discovery_step(self, serial):
        """Send discovery when due; True once sent. The first time, migrate any
        per-entity topics left by 1.1.0 using Home Assistant's procedure."""
        if not self._legacy_checked:
            if self._legacy_sub_at is None:
                self._serial = serial
                self._legacy_filter = legacy_topic_filter(serial, self.discovery_prefix)
                self.client.subscribe(self._legacy_filter, qos=1)
                self._legacy_sub_at = time.time()
                return False  # give retained messages a moment to arrive
            if time.time() - self._legacy_sub_at < 2:
                return False
            old = sorted(self._legacy_topics)
            if old:
                log.info("migrating %d per-entity discovery topics to device discovery", len(old))
                for t in old:
                    self.client.publish(t, MIGRATE_PAYLOAD, qos=1, retain=True)
            self.send_discovery(serial)
            for t in old:
                self.client.publish(t, "", qos=1, retain=True)
            self.client.unsubscribe(self._legacy_filter)
            self._legacy_checked = True
            return True
        self.send_discovery(serial)
        return True

    def publish(self, readings, connected, last_good, serial):
        if self.ha_discovery and self._discovery_needed and serial and self.client.is_connected():
            if self._discovery_step(serial):
                self._discovery_needed = False
                self._online = None
        online = "online" if connected else "offline"
        if online != self._online:
            self.client.publish(self.status_topic, online, qos=1, retain=True)
            self._online = online
        if connected:
            payload = {"dateTime": int(last_good), "serial": serial}
            payload.update(readings)
            if self.control:
                payload.update(self.control.status())
            self.client.publish(self.state_topic, json.dumps(payload), retain=self.retain)

    def stop(self):
        try:
            self.client.publish(self.status_topic, "offline", qos=1, retain=True).wait_for_publish(2)
        except Exception:
            pass
        self.client.loop_stop()
        self.client.disconnect()

# ====================================================================== EV ==
#
# Optional EV charger data, published by Home Assistant (or anything else) as
# JSON on an MQTT topic (default <prefix>/ev/state), e.g.
#   {"charging": true, "power": 7900, "session_energy": 12.3,
#    "current": 32.1, "voltage": 245, "cars": [{"name": "Kia", "soc": 64}]}
# power W, session_energy kWh, current A, voltage V; everything optional.
#
# With load_includes_ev = true (the CT clamp sits before the split to the
# charger, so the inverter's load figure includes the car), the charger's
# power is used to split the load:
#   load_power_non_essential = EV power
#   load_power_essential     = inverter load - EV power
#   load_power (total)       = inverter load, unchanged
# Only fresh data is used: after stale_after seconds without a message the
# readings fall back to the inverter's own figures.

EV_NUMBERS = {"power": "ev_power", "session_energy": "ev_session_energy",
              "current": "ev_current", "voltage": "ev_voltage"}
EV_CAR_KEYS = ("name", "soc", "range", "plugged", "charging", "target_soc", "ready_by")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) < 1e9 else None   # drop NaN / absurd


class EVFeed(object):
    def __init__(self, topic, stale_after=180, load_includes_ev=False):
        self.topic = topic
        self.stale_after = float(stale_after)
        self.load_includes_ev = bool(load_includes_ev)
        self.lock = threading.Lock()
        self.data = None
        self.received = 0.0

    def update(self, payload):
        try:
            raw = json.loads(payload)
            if not isinstance(raw, dict):
                raise ValueError("not a JSON object")
        except ValueError as e:
            log.warning("ev: ignoring bad message on %s: %s", self.topic, e)
            return
        d = {"charging": bool(raw.get("charging"))}
        for k in EV_NUMBERS:
            v = _num(raw.get(k))
            if v is not None:
                d[k] = v
        cars = []
        for car in (raw.get("cars") or [])[:4]:
            if isinstance(car, dict):
                cars.append({k: car[k] for k in EV_CAR_KEYS
                             if k in car and isinstance(car[k], (str, int, float, bool, type(None)))})
        d["cars"] = cars
        with self.lock:
            first = self.data is None
            self.data, self.received = d, time.time()
        if first:
            log.info("ev: first EV data received on %s", self.topic)

    def fresh(self):
        with self.lock:
            if self.data and time.time() - self.received <= self.stale_after:
                return dict(self.data)
        return None

    def apply(self, readings):
        """Add ev_* readings and, if configured, split the load. Returns a new dict."""
        d = self.fresh()
        out = dict(readings)
        if d is None:
            return out
        power = d.get("power", 0.0) if d.get("charging") or d.get("power") else 0.0
        out["ev_power"] = round(power)
        out["ev_charging"] = d["charging"]
        if "session_energy" in d:
            out["ev_session_energy"] = round(d["session_energy"], 2)
        if self.load_includes_ev and "load_power" in out:
            total = out["load_power"]
            ev = min(max(0, round(power)), max(0, total))
            out["load_power_non_essential"] = ev
            out["load_power_essential"] = total - ev
        return out

    def block(self):
        with self.lock:
            d, t = (dict(self.data) if self.data else None), self.received
        if d is None:
            return None
        d["last_updated"] = iso(t)
        d["connected"] = time.time() - t <= self.stale_after
        return d


# ================================================================= Control ==
#
# Optional "Battery mode" control (off unless [[Control]] enable = true).
# It is the ONLY code in this extension that writes to the inverter.
#
#   Normal              your original settings
#   Hold                battery max discharge current (211) = 0 A: the battery
#                       cannot discharge; solar can still charge it
#   Hold + grid charge  Hold, plus every time-of-use program grid-charges to
#                       grid_charge_soc (programs already doing so untouched)
#
# Safety:
#   * only registers in WRITABLE are ever written; values range-checked
#   * the original values are saved to state_file BEFORE the first write, and
#     every mode is "the saved originals, with these differences", so Normal
#     always writes back exactly what was saved
#   * in 274-279 only the two grid-charge bits are changed; mode/sell bits kept
#   * every write is read back and checked
#   * reverts to Normal at start-up (if a state file is left from a crash),
#     after max_hold_hours, and if MQTT has been disconnected for
#     mqtt_timeout_minutes
#   * retained MQTT commands are ignored, so nothing engages on reconnect

MODE_NORMAL, MODE_HOLD, MODE_HOLD_GRID = "Normal", "Hold", "Hold + grid charge"
MODES = (MODE_NORMAL, MODE_HOLD, MODE_HOLD_GRID)

REG_MAX_DISCHARGE = 211
PROG_CAP = tuple(range(268, 274))      # Prog1-6 Capacity (SOC %)
PROG_CHG = tuple(range(274, 280))      # Prog1-6 charge (bits 0-1), mode (2-4), sell (6)
WRITABLE = (REG_MAX_DISCHARGE,) + PROG_CAP + PROG_CHG
GRID_BITS, GRID_ON = 0x03, 0x01


def write_register(client, address, value, unit):
    """Write one holding register with function code 16, as Sunsynk requires."""
    if address not in WRITABLE:
        raise ValueError("register %d is not writable by this extension" % address)
    if not 0 <= int(value) <= 0xFFFF:
        raise ValueError("value %r out of range for register %d" % (value, address))
    for kw in ("device_id", "slave", "unit"):
        try:
            rr = client.write_registers(address=address, values=[int(value)], **{kw: unit})
            break
        except TypeError:
            continue
    else:
        raise RuntimeError("unsupported pymodbus version")
    if rr.isError():
        raise IOError("Modbus error writing register %d: %s" % (address, rr))


class BatteryControl(object):
    """Holds the requested mode and applies it from the poller thread."""

    def __init__(self, state_file, max_hold_hours=8.0, mqtt_timeout_minutes=10.0,
                 grid_charge_soc=100):
        self.state_file = state_file
        self.max_hold = float(max_hold_hours) * 3600
        self.mqtt_timeout = float(mqtt_timeout_minutes) * 60
        self.grid_charge_soc = int(grid_charge_soc)
        if not 10 <= self.grid_charge_soc <= 100:
            raise ValueError("grid_charge_soc must be 10-100")
        self.lock = threading.Lock()
        self.mode = MODE_NORMAL          # what the inverter is set to
        self.requested = MODE_NORMAL     # what was asked for
        self.engaged_at = None
        self.baseline = None             # {reg: original value}
        self.last_error = None
        self.mqtt_down_since = None
        self.reason = "start-up"
        state = self._load_state()
        if state and state.get("baseline"):
            # Left over from a crash or restart: put the originals back.
            self.baseline = {int(k): int(v) for k, v in state["baseline"].items()}
            self.mode = state.get("mode", MODE_HOLD)
            self.requested = MODE_NORMAL
            self.reason = "restoring after restart"
            log.warning("control: found saved originals from %s (mode %s); restoring them",
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(state.get("engaged_at", 0))),
                        self.mode)

    # ---------------------------------------------------------- requests --
    def request(self, mode, reason):
        mode = {m.lower(): m for m in MODES}.get(str(mode).strip().lower())
        if mode is None:
            log.warning("control: ignoring unknown mode request")
            return
        with self.lock:
            if mode != self.requested:
                log.info("control: %s requested (%s)", mode, reason)
            self.requested, self.reason = mode, reason

    def mqtt_state(self, connected):
        with self.lock:
            if connected:
                self.mqtt_down_since = None
            elif self.mqtt_down_since is None:
                self.mqtt_down_since = time.time()

    def status(self):
        with self.lock:
            return {"battery_mode": self.mode, "battery_mode_requested": self.requested,
                    "battery_mode_error": self.last_error}

    # ------------------------------------------------------------- state --
    def _load_state(self):
        try:
            with open(self.state_file) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _save_state(self):
        atomic_write_json(self.state_file, {
            "mode": self.mode, "engaged_at": self.engaged_at,
            "baseline": {str(k): v for k, v in self.baseline.items()}})

    def _clear_state(self):
        try:
            os.unlink(self.state_file)
        except FileNotFoundError:
            pass

    # ----------------------------------------------------------- targets --
    def _targets(self, mode, live):
        """Register values for `mode`: the originals, with differences."""
        b = self.baseline
        t = {REG_MAX_DISCHARGE: b[REG_MAX_DISCHARGE]}
        for cap, chg in zip(PROG_CAP, PROG_CHG):
            t[cap] = b[cap]
            t[chg] = (live[chg] & ~GRID_BITS) | (b[chg] & GRID_BITS)
        if mode in (MODE_HOLD, MODE_HOLD_GRID):
            t[REG_MAX_DISCHARGE] = 0
        if mode == MODE_HOLD_GRID:
            for cap, chg in zip(PROG_CAP, PROG_CHG):
                already = (b[chg] & GRID_BITS) & GRID_ON and b[cap] >= self.grid_charge_soc
                if not already:
                    t[cap] = self.grid_charge_soc
                    t[chg] = (live[chg] & ~GRID_BITS) | GRID_ON
        return t

    @staticmethod
    def _check_baseline(b):
        if not 0 <= b[REG_MAX_DISCHARGE] <= 240:
            raise ValueError("unexpected max discharge current %d A" % b[REG_MAX_DISCHARGE])
        for cap in PROG_CAP:
            if not 0 <= b[cap] <= 100:
                raise ValueError("unexpected program SOC %d %% in register %d" % (b[cap], cap))

    # ------------------------------------------------------------- apply --
    def service(self, client, unit):
        """Called from the poller thread after each poll. Applies the
        requested mode and runs the watchdogs."""
        now = time.time()
        with self.lock:
            if self.mode != MODE_NORMAL or self.requested != MODE_NORMAL:
                if self.engaged_at and now - self.engaged_at > self.max_hold:
                    if self.requested != MODE_NORMAL:
                        log.warning("control: held for more than %.1f h; reverting to Normal",
                                    self.max_hold / 3600)
                    self.requested, self.reason = MODE_NORMAL, "max_hold_hours"
                if self.mqtt_down_since and now - self.mqtt_down_since > self.mqtt_timeout:
                    if self.requested != MODE_NORMAL:
                        log.warning("control: MQTT down for %.0f min; reverting to Normal",
                                    (now - self.mqtt_down_since) / 60)
                    self.requested, self.reason = MODE_NORMAL, "MQTT down"
            want, have = self.requested, self.mode
        if want == have and not (want == MODE_NORMAL and self.baseline):
            return
        try:
            live = read_block(client, 211, 1, unit)
            live.update(read_block(client, 268, 12, unit))
            if self.baseline is None:
                if want == MODE_NORMAL:
                    return
                self._check_baseline(live)
                self.baseline = {r: live[r] for r in WRITABLE}
                self.engaged_at = now
                self._save_state()          # originals saved BEFORE any write
                log.info("control: saved original settings to %s", self.state_file)
            targets = self._targets(want, live)
            changed = []
            for reg in WRITABLE:
                if live[reg] != targets[reg]:
                    write_register(client, reg, targets[reg], unit)
                    changed.append(reg)
                    time.sleep(0.1)
            if changed:
                back = read_block(client, 211, 1, unit)
                back.update(read_block(client, 268, 12, unit))
                bad = [r for r in changed if back[r] != targets[r]]
                if bad:
                    raise IOError("read-back mismatch on registers %s" % bad)
            with self.lock:
                self.mode = want
                self.last_error = None
            if want == MODE_NORMAL:
                self.baseline, self.engaged_at = None, None
                self._clear_state()
                log.info("control: Normal - original settings restored (%d registers written: %s)",
                         len(changed), changed)
            else:
                self._save_state()
                log.info("control: %s active (%d registers written: %s)", want, len(changed), changed)
        except Exception as e:
            with self.lock:
                self.last_error = str(e)
            log.error("control: could not apply %s: %s (will retry)", want, e)


# ================================================================ All-time ==

# All-time totals, as the old Solar Assistant service worked them out: the
# daily counters are saved each archive record; the daily summary of each
# holds that day's maximum (= the day's final total), so the all-time figure
# is the sum of those maxima, plus today's live counter.
ALLTIME_COLS = {
    "generation": "pv_energy_today",
    "import": "grid_import_today",
    "export": "grid_export_today",
    "usage": "load_energy_today",
    "batt_in": "battery_charge_today",
    "batt_out": "battery_discharge_today",
}
# key -> our live field for today's part
ALLTIME_TODAY_FIELDS = {
    "generation": "pv_energy_today",
    "import": "grid_import_today",
    "export": "grid_export_today",
    "usage": "load_energy_today",
}


def start_of_day(ts):
    try:
        import weeutil.weeutil
        return weeutil.weeutil.startOfDay(ts)
    except ImportError:
        t = time.localtime(ts)
        return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def read_alltime(dbm, today, peak_cols):
    """Past days' totals and peaks from a WeeWX database manager."""
    daykeys = getattr(dbm, "daykeys", ())
    days = {}
    for key, col in ALLTIME_COLS.items():
        if col not in daykeys:
            days[key] = {}
            continue
        rows = dbm.genSql("SELECT dateTime, max FROM %s_day_%s WHERE dateTime < ? AND max IS NOT NULL"
                          % (dbm.table_name, col), (today,))
        days[key] = {int(r[0]): float(r[1]) for r in rows}
    past = {k: sum(days[k].values()) for k in ("generation", "import", "export")}
    # Usage: the recorded figure where there is one; otherwise the energy
    # balance (PV + import + battery out - export - battery in).
    usage, estimated = 0.0, 0
    for d in set(days["generation"]) | set(days["import"]) | set(days["export"]):
        if d in days["usage"]:
            usage += days["usage"][d]
        else:
            bal = (days["generation"].get(d, 0) + days["import"].get(d, 0) + days["batt_out"].get(d, 0)
                   - days["export"].get(d, 0) - days["batt_in"].get(d, 0))
            usage += max(bal, 0.0)
            estimated += 1
    past["usage"] = usage
    first = [min(v) for k, v in days.items() if v and k in ("generation", "import", "export", "usage")]
    past_peaks = {}
    for which, col in peak_cols.items():
        past_peaks[which] = None
        if col in daykeys:
            row = dbm.getSql("SELECT max, maxtime FROM %s_day_%s WHERE dateTime < ? AND max IS NOT NULL "
                             "AND maxtime IS NOT NULL ORDER BY max DESC LIMIT 1" % (dbm.table_name, col),
                             (today,))
            if row:
                past_peaks[which] = (float(row[0]), int(row[1]))
    today_peaks = {}
    for which, col in peak_cols.items():
        if col in daykeys:
            row = dbm.getSql("SELECT max, maxtime FROM %s_day_%s WHERE dateTime = ?"
                             % (dbm.table_name, col), (today,))
            if row and row[0] is not None and row[1] is not None:
                today_peaks[which] = (float(row[0]), int(row[1]))
    return {"since": min(first) if first else today, "usage_estimated_days": estimated,
            "past": past, "past_peaks": past_peaks}, today_peaks


# ================================================================== Poller ==

class SunsynkPoller(object):
    """Polls the inverter in a background thread and maintains the JSON file."""

    def __init__(self, port="/dev/ttyUSB0", modbus_id=1, baudrate=9600,
                 poll_interval=10, stale_after=60, json_path="solar_data.json",
                 timeout=3, mqtt=None, array_watts=None, control=None, ev=None):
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
        self.mqtt = mqtt
        self.ev = ev
        if mqtt is not None and ev is not None:
            mqtt.ev = ev
        self.control = control
        if mqtt is not None and control is not None:
            mqtt.control = control
        self.array_watts = array_watts
        self.alltime_past = None   # set by the service from the database
        self.peaks = {k: {"day": None, "power": None, "time": None} for k in ("load", "pv")}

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
        data = {topic + "/state": {"value": solar_assistant_value(f, values[f]), "timestamp": stamp}
                for f, topic in TOPIC_MAP.items() if f in values}
        with self.lock:
            alltime = self._alltime_block(values)
            today_peak = self._peak_block("load")
            today_pv_peak = self._peak_block("pv")
        return {
            "last_updated": stamp,
            "connected": connected,
            "message_count": total,      # read attempts
            "packet_count": ok,          # successful reads
            "unique_topics": len(data),
            "serial": serial,
            "source": "weewx-sunsynk %s %s id %d" % (VERSION, self.port, self.modbus_id),
            "alltime": alltime,
            "today_peak": today_peak,
            "today_pv_peak": today_pv_peak,
            "ev": self.ev.block() if self.ev else None,
            "data": data,
        }

    # ---------------------------------------------------- peaks / all-time --
    # The same "alltime", "today_peak" and "today_pv_peak" blocks the old
    # Solar Assistant service wrote (DivumWX's All Time and Peak rows).

    def _peak_candidate(self, which, power, when):
        """Keep `power` (W) at `when` if it beats today's peak. Lock held."""
        day = start_of_day(when)
        pk = self.peaks[which]
        if pk["day"] != day:
            if pk["day"] is not None and day < pk["day"]:
                return
            pk = self.peaks[which] = {"day": day, "power": None, "time": None}
        if power is not None and (pk["power"] is None or power > pk["power"]):
            pk["power"] = power
            pk["time"] = int(when)

    def _efficiency(self, power):
        if power is None or not self.array_watts:
            return None
        return round(power / self.array_watts * 100, 1)

    def _peak_block(self, which):
        """Today's peak, or None. Lock held."""
        pk = self.peaks[which]
        if pk["power"] is None or pk["day"] != start_of_day(time.time()):
            return None
        out = {"power": round(pk["power"]), "time": pk["time"]}
        if which == "pv":
            out["efficiency"] = self._efficiency(pk["power"])
        return out

    def _alltime_block(self, values):
        """Past days from the database + today's live counters. Lock held."""
        if not self.alltime_past:
            return None
        out = {"since": self.alltime_past["since"],
               "usage_estimated_days": self.alltime_past["usage_estimated_days"]}
        for key, field in ALLTIME_TODAY_FIELDS.items():
            today = values.get(field) if self.is_connected() else None
            try:
                today = float(today)
            except (TypeError, ValueError):
                today = 0.0
            out[key] = round(self.alltime_past["past"].get(key, 0.0) + today, 2)
        for which, prefix in (("load", "peak_"), ("pv", "pv_peak_")):
            best = self.alltime_past.get("past_peaks", {}).get(which)
            tp = self._peak_block(which)
            if tp and (best is None or tp["power"] > best[0]):
                best = (tp["power"], tp["time"])
            out[prefix + "power"] = round(best[0]) if best else None
            out[prefix + "time"] = best[1] if best else None
            if which == "pv":
                out["pv_peak_efficiency"] = self._efficiency(best[0]) if best else None
        return out

    def set_alltime_past(self, alltime_past):
        with self.lock:
            self.alltime_past = alltime_past

    def seed_peak(self, which, power, when):
        with self.lock:
            self._peak_candidate(which, power, when)

    def poll_once(self):
        self.reads_total += 1
        try:
            if not self.client.connected and not self.client.connect():
                raise IOError("cannot open %s" % self.port)
            if self.serial is None:
                self.serial = read_serial_number(self.client, self.modbus_id)
                log.info("inverter serial %s on %s id %d", self.serial, self.port, self.modbus_id)
            data = read_inverter(self.client, self.modbus_id)
            if self.ev:
                data = self.ev.apply(data)
            now = time.time()
            with self.lock:
                self.latest = data
                self.last_good = now
                self.reads_ok += 1
                self._peak_candidate("load", data.get("load_power"), now)   # total load
                self._peak_candidate("pv", data.get("pv_power"), now)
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
        if self.control:
            if self.mqtt:
                self.control.mqtt_state(self.mqtt.client.is_connected())
            if self.client.connected:
                self.control.service(self.client, self.modbus_id)
        if self.mqtt:
            try:
                with self.lock:
                    readings, last_good = dict(self.latest), self.last_good
                self.mqtt.publish(readings, connected, last_good, self.serial)
            except Exception as e:
                log.error("MQTT publish failed: %s", e)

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
        if self.mqtt:
            self.mqtt.start()
        self.thread = threading.Thread(target=self._run, name="sunsynk-modbus", daemon=True)
        self.thread.start()
        log.info("polling %s every %ss, writing %s", self.port, self.poll_interval,
                 self.json_path or "(no JSON file)")

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=self.poll_interval + 15)
        if self.mqtt:
            self.mqtt.stop()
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
        # pymodbus logs every byte at DEBUG; keep it quiet even when WeeWX debug is on
        if not to_bool(c.get("log_pymodbus"), False):
            logging.getLogger("pymodbus").setLevel(logging.WARNING)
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
        self.field_names = str(c.get("field_names", "native")).strip().lower()
        if self.field_names not in ("native", "solar_assistant"):
            log.warning("field_names = %s not understood; using native", self.field_names)
            self.field_names = "native"
        self.config_dict = config_dict
        self.alltime_binding = c.get("alltime_binding", "auto")
        # Peak total load is saved under a different name in each naming scheme
        self.peak_cols = {"load": "load_power_non_essential" if self.field_names == "solar_assistant"
                          else "load_power", "pv": "pv_power"}
        mqtt_pub = self.make_mqtt(c.get("MQTT", {}))
        control = self.make_control(c.get("Control", {}), mqtt_pub, config_dict)
        ev = self.make_ev(c.get("EV", {}), mqtt_pub)
        self.poller = SunsynkPoller(
            port=c.get("port", "/dev/ttyUSB0"),
            modbus_id=int(c.get("modbus_id", 1)),
            baudrate=int(c.get("baudrate", 9600)),
            poll_interval=float(c.get("poll_interval", 10)),
            stale_after=float(c.get("stale_after", 60)),
            json_path=json_path,
            timeout=float(c.get("timeout", 3)),
            mqtt=mqtt_pub,
            array_watts=self.array_watts(config_dict, c),
            control=control,
            ev=ev,
        )
        self.update_alltime()
        self.poller.start()
        if to_bool(c.get("update_loop"), True):
            self.bind(weewx.NEW_LOOP_PACKET, self.new_loop_packet)
        self.bind(weewx.NEW_ARCHIVE_RECORD, self.new_archive_record)
        log.info("weewx-sunsynk %s started (field names: %s)", VERSION, self.field_names)

    @staticmethod
    def array_watts(config_dict, c):
        """Rated PV array watts: [SunsynkModbus] solar_array_watts, else
        [DivumWXCards] solar_array_watts (as the DivumWX solar cards use)."""
        for raw in (c.get("solar_array_watts"),
                    config_dict.get("DivumWXCards", {}).get("solar_array_watts")):
            try:
                w = float(str(raw or "").strip().rstrip("Ww"))
            except ValueError:
                continue
            if w > 0:
                return w
        return None

    def _alltime_manager(self):
        binding = self.alltime_binding
        if binding == "auto":
            binding = "wx_binding"
            try:
                from user.divumwx import extras_database_exists, EXTRAS_BINDING
                if extras_database_exists(self.config_dict):
                    binding = EXTRAS_BINDING
            except Exception:
                pass
        return binding, self.engine.db_binder.get_manager(binding)

    def update_alltime(self):
        """Runs in WeeWX's main thread (start-up and each archive record),
        where the engine's database managers may be used."""
        try:
            binding, dbm = self._alltime_manager()
            today = start_of_day(time.time())
            past, today_peaks = read_alltime(dbm, today, self.peak_cols)
            self.poller.set_alltime_past(past)
            for which, (power, when) in today_peaks.items():
                self.poller.seed_peak(which, power, when)
            if not getattr(self, "_alltime_logged", False):
                self._alltime_logged = True
                log.info("all-time totals from %s since %s: %s", binding,
                         time.strftime("%Y-%m-%d", time.localtime(past["since"])),
                         ", ".join("%s %.1f kWh" % kv for kv in sorted(past["past"].items())))
        except Exception as e:
            log.warning("all-time totals unavailable: %s", e)

    def new_archive_record(self, event):
        self.update_alltime()

    @staticmethod
    def make_ev(e, mqtt_pub):
        if not to_bool(e.get("enable"), False):
            return None
        if mqtt_pub is None:
            log.error("ev: [[EV]] needs [[MQTT]] enabled; EV data is OFF")
            return None
        topic = e.get("topic") or (mqtt_pub.prefix + "/ev/state")
        feed = EVFeed(topic, stale_after=float(e.get("stale_after", 180)),
                      load_includes_ev=to_bool(e.get("load_includes_ev"), False))
        log.info("ev: ENABLED, listening on %s (load_includes_ev=%s, stale after %ss)",
                 topic, feed.load_includes_ev, int(feed.stale_after))
        return feed

    @staticmethod
    def make_control(k, mqtt_pub, config_dict):
        if not to_bool(k.get("enable"), False):
            return None
        if mqtt_pub is None:
            log.error("control: [[Control]] needs [[MQTT]] enabled; control is OFF")
            return None
        state_file = k.get("state_file") or os.path.join(
            config_dict.get("WEEWX_ROOT", ""), "sunsynk_control_state.json")
        try:
            ctl = BatteryControl(state_file,
                                 max_hold_hours=float(k.get("max_hold_hours", 8)),
                                 mqtt_timeout_minutes=float(k.get("mqtt_timeout_minutes", 10)),
                                 grid_charge_soc=int(k.get("grid_charge_soc", 100)))
        except ValueError as e:
            log.error("control: bad [[Control]] setting: %s; control is OFF", e)
            return None
        log.info("control: ENABLED (max hold %s h, grid charge to %d %%, state file %s)",
                 k.get("max_hold_hours", 8), ctl.grid_charge_soc, state_file)
        return ctl

    @staticmethod
    def make_mqtt(m):
        if not to_bool(m.get("enable"), False):
            return None
        try:
            pub = MqttPublisher(
                host=m.get("host", "localhost"),
                port=int(m.get("port", 1883)),
                username=m.get("username") or None,
                password=m.get("password") or os.environ.get("SUNSYNK_MQTT_PASSWORD") or None,
                prefix=m.get("prefix", "sunsynk"),
                client_id=m.get("client_id", "weewx-sunsynk-%d" % os.getpid()),
                tls=to_bool(m.get("tls"), False),
                retain=to_bool(m.get("retain"), False),
                ha_discovery=to_bool(m.get("ha_discovery"), True),
                discovery_prefix=m.get("discovery_prefix", "homeassistant"),
                device_name=m.get("device_name", "Sunsynk Inverter"),
                entity_prefix=m.get("entity_prefix") or None,
            )
        except ImportError:
            log.error("MQTT enabled but paho-mqtt is not installed (pip install paho-mqtt); "
                      "continuing without MQTT")
            return None
        log.info("MQTT enabled: %s:%s prefix %s, Home Assistant discovery %s",
                 pub.host, pub.port, pub.prefix, "on" if pub.ha_discovery else "off")
        return pub

    def new_loop_packet(self, event):
        packet = event.packet
        readings = self.poller.fresh_readings()
        if self.field_names == "solar_assistant":
            # As the old Solar Assistant service: its names, meanings and signs,
            # temperatures in plain degC (DivumWX's extras columns have no unit group)
            readings = solar_assistant_fields(readings)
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
