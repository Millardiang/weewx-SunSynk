# Home Assistant

weewx-sunsynk can publish to an MQTT broker using **Home Assistant MQTT
device discovery**, alongside the JSON file and WeeWX LOOP data. Home Assistant creates the inverter as one device,
*Sunsynk Inverter*, with 43 entities automatically. No YAML, HACS or custom
integration is needed.

```
 Inverter ──RS485──▶ WeeWX + weewx-sunsynk ──MQTT──▶ Mosquitto broker ──▶ MQTT integration ──▶ device + 43 entities
```

These steps use the menu names of current Home Assistant releases (2026.x).
Since 2026.2, what used to be called **add-ons** are called **apps**.

## 1. Install the Mosquitto broker app

*(Home Assistant OS or Supervised. Using Container or Core? See
[No apps?](#no-apps-container-or-core-installs) below.)*

1. Go to **Settings → Apps → Install app**.
2. Find **Mosquitto broker**, select it and select **Install**.
3. When it has installed, select **Start**. Turning on **Start on boot** and
   **Watchdog** is a good idea.

Skip this if you already run Mosquitto, for example for Zigbee2MQTT.

## 2. Set up the MQTT integration

Once the broker is running, Home Assistant finds it on its own:

1. Go to **Settings → Devices & services**.
2. **MQTT** appears at the top as a **Discovered** integration. Select
   **Add**, then **Submit**.

If it doesn't appear, select **+ Add integration**, search for **MQTT** and
follow the steps. MQTT discovery is on by default; leave it on. If MQTT is
already set up (e.g. for Zigbee2MQTT), there's nothing to do here.

## 3. Create a login for WeeWX

The broker doesn't allow anonymous connections, so WeeWX needs a username
and password. Choose one:

**Option A: a Home Assistant user** (simplest). The Mosquitto app accepts
Home Assistant logins.

1. Go to **Settings → People → Users** and select **Add user**.
   If you can't see the *Users* tab, turn on **Advanced mode** in your user
   profile first.
2. Name it e.g. `sunsynk`, set a password, and leave *Administrator* off.
   The names `homeassistant` and `addons` are reserved.

**Option B: a broker-only login**

1. Go to **Settings → Apps → Mosquitto broker → Configuration**.
2. Under **Logins** add:
   ```yaml
   - username: sunsynk
     password: a-long-random-password
   ```
3. **Save**, then restart the app from its **Info** tab.

## 4. Turn on MQTT in WeeWX

Install the MQTT library into the Python environment that runs WeeWX:

```bash
source ~/weewx-venv/bin/activate && pip install paho-mqtt        # pip install of WeeWX
sudo pip3 install --break-system-packages paho-mqtt               # Debian package install
```

Then, in `weewx.conf`, switch on the `[[MQTT]]` subsection the installer
added under `[SunsynkModbus]`:

```ini
[SunsynkModbus]
    ...
    [[MQTT]]
        enable = true
        host = 192.168.1.20          # your Home Assistant's IP address
        port = 1883
        username = sunsynk
        password = a-long-random-password
        ha_discovery = true          # the default
```

Restart WeeWX. The log should show:

```
INFO user.sunsynk_modbus: MQTT enabled: 192.168.1.20:1883 prefix sunsynk, Home Assistant discovery on
INFO user.sunsynk_modbus: MQTT connected to 192.168.1.20:1883
INFO user.sunsynk_modbus: published Home Assistant device discovery (43 entities) to homeassistant/device/sunsynk_2207123456/config
```

## 5. Find the device

Go to **Settings → Devices & services → MQTT** and open **Sunsynk Inverter**
under *Devices*. All entities are there and update every poll.

## Entities

Entity IDs start with `sensor.sunsynk_` or `binary_sensor.sunsynk_`:

| Group | Entities |
|---|---|
| PV | `pv_power`, `pv1_power`, `pv2_power`, `pv1_voltage`*, `pv1_current`*, `pv2_voltage`*, `pv2_current`* |
| Grid | `grid_power` (+ import / − export), `grid_import_power`, `grid_export_power`, `grid_voltage`, `grid_frequency`, `grid_ct_power`*, `grid_ld_power`* |
| Load | `load_power`, `load_power_essential`, `load_power_non_essential`, `inverter_power` |
| Battery | `battery_soc`, `battery_power` (+ discharge / − charge), `battery_voltage`, `battery_current`, `battery_temperature` |
| Energy today | `pv_energy_today`, `grid_import_today`, `grid_export_today`, `battery_charge_today`, `battery_discharge_today`, `load_energy_today` |
| Energy lifetime | `pv_energy_total`, `grid_import_total`, `grid_export_total`, `battery_charge_total`, `battery_discharge_total`, `load_energy_total` |
| Status | `device_mode`, `work_mode`, `running_state`*, `work_mode_code`*, `dc_temperature`*, `ac_temperature`* |
| Binary | `binary_sensor.sunsynk_grid_connected`, `binary_sensor.sunsynk_problem` |

\* listed under *Diagnostic* on the device page.

* `problem` is on when the inverter reports Alarm or Fault.
* `grid_connected` goes off during a grid outage, which is useful for
  power-cut alerts.
* If the inverter stops answering, or WeeWX stops, every entity shows
  **Unavailable** rather than an old value.

## Energy dashboard

Go to **Settings → Dashboards → Energy** and add:

| Energy dashboard setting | Entity |
|---|---|
| Grid consumption | `sensor.sunsynk_grid_import_total` |
| Return to grid | `sensor.sunsynk_grid_export_total` |
| Solar production | `sensor.sunsynk_pv_energy_total` |
| Battery: energy going in | `sensor.sunsynk_battery_charge_total` |
| Battery: energy coming out | `sensor.sunsynk_battery_discharge_total` |

Use the lifetime `*_total` sensors. They're more robust than the daily ones
if a reading is missed around midnight.

## Example automations

Paste into **Settings → Automations & scenes → Create automation → ⋮ → Edit in
YAML**.

Alert on a power cut:

```yaml
alias: Grid power lost
triggers:
  - trigger: state
    entity_id: binary_sensor.sunsynk_grid_connected
    to: "off"
    for: "00:00:30"
actions:
  - action: notify.notify
    data:
      message: "Grid power lost. Battery at {{ states('sensor.sunsynk_battery_soc') }}%"
```

Run an appliance on surplus solar:

```yaml
alias: Water heater on solar surplus
triggers:
  - trigger: numeric_state
    entity_id: sensor.sunsynk_grid_export_power
    above: 2500
    for: "00:05:00"
conditions:
  - condition: numeric_state
    entity_id: sensor.sunsynk_battery_soc
    above: 90
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.water_heater
```

## Options

All options go in `[SunsynkModbus] [[MQTT]]`:

| Option | Default | Description |
|---|---|---|
| `enable` | `false` | Turn MQTT on. |
| `host` | `localhost` | Broker address. |
| `port` | `1883` | Broker port (8883 with TLS). |
| `username` / `password` | empty | Broker login. `SUNSYNK_MQTT_PASSWORD` in WeeWX's environment also works. |
| `prefix` | `sunsynk` | Topic prefix: `<prefix>/state`, `<prefix>/status`. |
| `client_id` | `weewx-sunsynk-<pid>` | Must be unique on the broker. |
| `tls` | `false` | Use TLS with the system CA certificates. |
| `retain` | `false` | Retain state messages. |
| `ha_discovery` | `true` | Publish Home Assistant discovery. |
| `discovery_prefix` | `homeassistant` | Must match the MQTT integration's discovery prefix (normally left as is). |
| `device_name` | `Sunsynk Inverter` | Device name in Home Assistant. |
| `entity_prefix` | same as `prefix` | Start of entity IDs, e.g. `sensor.sunsynk_pv_power`. |

## Checking what's sent

On the MQTT integration, select **Configure**. Under **Listen to a topic**
enter `sunsynk/#` (readings) or `homeassistant/device/#` (discovery) and
select **Start listening**.

From any Linux machine:

```bash
mosquitto_sub -h 192.168.1.20 -u sunsynk -P '...' -t 'sunsynk/#' -v
```

## Troubleshooting

| Symptom | Check |
|---|---|
| Log shows `paho-mqtt is not installed` | Install it into WeeWX's Python environment (step 4). |
| Log never shows `MQTT connected` | Host and port. Port 1883 must be reachable from the WeeWX machine. |
| `MQTT connected` then repeated disconnects | Wrong username or password (Mosquitto rejects the login), or another client using the same `client_id`. |
| Connected, but no device in Home Assistant | MQTT discovery must be on in the MQTT integration (**Configure → Re-configure MQTT**), and `discovery_prefix` must match it. |
| All entities *Unavailable* | WeeWX can't read the inverter. See [troubleshooting.md](troubleshooting.md). |
| Device deleted but it comes back | WeeWX re-sends discovery when it starts and when Home Assistant restarts. Set `ha_discovery = false` first (see below). |

## How it works

* weewx-sunsynk publishes **one retained message** describing the whole
  device to `homeassistant/device/sunsynk_<serial>/config`. It lists every
  entity under `cmps`, with the shared state topic and availability at the top.
* It re-sends this when it connects to the broker and whenever Home Assistant
  restarts (Home Assistant announces `online` on `homeassistant/status`).
* Every entity takes its value from the JSON on `sunsynk/state`.
* Availability comes from `sunsynk/status` (`online` / `offline`, with an MQTT
  last-will so the broker marks it offline if the program dies).
* Entity IDs are set with `default_entity_id`, the current Home Assistant
  method (`object_id` is no longer used for this).
* **Read-only**: nothing in Home Assistant can change inverter settings.

### Upgrading from 1.1.0

Version 1.1.0 used one discovery message per entity. 1.2.0 moves to device
discovery automatically on first start, using Home Assistant's migration
procedure, so entity IDs, history, names and dashboard cards are kept. The log
shows `migrating 43 per-entity discovery topics to device discovery` once.

## Removing the device

1. Set `ha_discovery = false` (or `enable = false`) in `[[MQTT]]` and restart WeeWX.
2. In Home Assistant open the device and select **⋮ → Delete**. This also
   clears its discovery message from the broker.

## No apps? (Container or Core installs)

Apps are only available on Home Assistant OS and Supervised installs. With
Container or Core, run Mosquitto yourself, e.g. with Docker:

```bash
docker run -d --name mosquitto --restart unless-stopped -p 1883:1883 \
    -v mosquitto:/mosquitto eclipse-mosquitto
```

Mosquitto 2.x only accepts connections from the local machine until it has a
config file. Give it a `mosquitto.conf` containing `listener 1883` and a
`password_file`, and create the login with `mosquitto_passwd`. Then add the
**MQTT** integration in Home Assistant with **+ Add integration → MQTT** and
enter the broker's address and login.

## Without discovery

With `ha_discovery = false`, readings are still published as JSON on
`sunsynk/state` for Node-RED, openHAB or hand-written Home Assistant MQTT
sensors, e.g.

```yaml
mqtt:
  sensor:
    - name: "Solar PV power"
      state_topic: "sunsynk/state"
      value_template: "{{ value_json.pv_power }}"
      unit_of_measurement: "W"
      device_class: power
      state_class: measurement
      availability_topic: "sunsynk/status"
```

## WeeWX is unaffected

MQTT runs in the same background thread as the inverter polling. A missing
broker never delays WeeWX, and the JSON file and LOOP data carry on as normal.
