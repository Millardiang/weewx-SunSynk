# Battery mode control (optional)

weewx-sunsynk is read-only unless you switch this on. When enabled, it adds a
**Battery mode** control to Home Assistant (over MQTT) that can stop the house
battery discharging, for example so it doesn't drain into an EV on the
grid-side of the inverter.

| Mode | What it does |
|---|---|
| **Normal** | Your original inverter settings. |
| **Hold** | Battery *max discharge current* (register 211) set to 0 A: the battery **cannot discharge**; solar can still charge it. Nothing else changes. |
| **Hold + grid charge** | Hold, plus every time-of-use program grid-charges the battery to `grid_charge_soc` (default 100 %). Programs already grid-charging to that level are left untouched. |

## Why this approach

With the EV charger wired on the grid side and the inverter in *Zero Export*
mode, the CT clamp sees the car's load and the inverter discharges the
battery to cover it. **Hold** stops that for exactly as long as needed and
works in any time-of-use slot. With Intelligent Octopus Go, whenever Octopus
schedules the car outside 23:30–05:30, the whole house gets the off-peak rate,
which is a good time to charge the battery too: **Hold + grid charge**.

## Safety

This is the only part of weewx-sunsynk that writes to the inverter, so it is
deliberately narrow:

* **Allow-list.** Only register 211 and the time-of-use program SOC/charge
  registers (268–279) can ever be written. Anything else is refused.
* **Originals first.** Before the first change, the current values are saved
  to a state file. Every mode is *"the saved originals, with these
  differences"*, so **Normal always writes back exactly what was saved**.
* **Bit-exact.** In registers 274–279 only the two grid-charge bits are
  changed. Program mode and "sell" bits are left as they are.
* **Verified.** Every change is read back from the inverter and checked.
* **Fail-safe to Normal.**
  * at WeeWX start-up, if a state file was left behind (crash, power cut);
  * after `max_hold_hours` in Hold (default 8 h);
  * if MQTT has been disconnected for `mqtt_timeout_minutes` (default 10).
* **No surprises.** Retained MQTT commands are ignored, so nothing engages
  just because WeeWX or the broker restarted. Unknown modes are ignored.
* **Logged.** Every request, write and revert is in the WeeWX log
  (`grep "control:"`).
* Settings you change on the inverter screen *while* a hold is active are
  overwritten with the saved originals when it ends. Make changes in Normal.

## Enabling

Requires `[[MQTT]]` to be enabled (see [home-assistant.md](home-assistant.md)).
In `weewx.conf`:

```ini
[SunsynkModbus]
    ...
    [[Control]]
        enable = true
        max_hold_hours = 8
        mqtt_timeout_minutes = 10
        grid_charge_soc = 100
        # state_file = /home/<you>/weewx-data/sunsynk_control_state.json   (default: WEEWX_ROOT)
```

Restart WeeWX. The log shows:

```
control: ENABLED (max hold 8 h, grid charge to 100 %, state file .../sunsynk_control_state.json)
published Home Assistant device discovery (44 entities) ...
```

and Home Assistant gets **select.sunsynk_battery_mode** on the inverter device.

## First test (do this while watching)

1. Note **Battery Setting → Max A Discharge** on the inverter screen (e.g. 80 A).
2. In Home Assistant set **Battery mode** to **Hold**. Within ~10 s the log
   shows `control: Hold active (1 registers written: [211])` and the inverter
   screen shows Max A Discharge **0**. Battery power drops to ~0 W.
3. Set **Normal**. The log shows `original settings restored` and the screen
   shows your original value again.
4. Optionally repeat with **Hold + grid charge** and check **System Mode**:
   the daytime programs show the Grid tick and SOC 100 %; back on **Normal**
   they return to how they were.

## Automating it (Intelligent Octopus Go + Hypervolt)

Install from **Settings → Marketplace** (Home Assistant 2026.11 and later; HACS on
older versions):

* **Octopus Energy** (BottlecapDave): provides an
  `..._intelligent_dispatching` binary sensor that is on during Octopus's
  scheduled smart-charge slots (the ones that make the whole house cheap). It
  may stay off during the fixed 23:30-05:30 window; the automation handles that
  window by the clock, so this doesn't matter. The entity ID may contain an
  internal device ID rather than your account number.
* **Hypervolt Charger** (gndean): provides the *Charging Readiness*
  sensor (`Charging` / `Ready` / `Not Ready - Force Stopped`), used to spot a
  boost charge at peak rate. The automation compares it case-insensitively.

Then add the automation in
[`examples/ha-automation-ev-battery.yaml`](../examples/ha-automation-ev-battery.yaml)
(**Settings → Automations & scenes → Create automation → ⋮ → Edit in YAML**),
replacing the two entity IDs marked `CHANGE ME`:

| Time / situation | Battery mode |
|---|---|
| 23:30–05:30 | Normal (the inverter's own overnight program already grid-charges) |
| Octopus dispatching outside 23:30–05:30 | Hold + grid charge |
| Hypervolt *Charging*, not a cheap slot (boost) | Hold |
| Anything else | Normal |

It re-checks on every change, at 23:30 and 05:30, at Home Assistant start-up,
and every 5 minutes, so a missed message corrects itself.

## Watching it

* Home Assistant: the *Battery mode* entity's history and logbook.
* MQTT `sunsynk/state` carries `battery_mode` (what the inverter is set to),
  `battery_mode_requested` and `battery_mode_error` (last failure, if any).
* WeeWX log: `sudo journalctl -u weewx | grep "control:"`.

## Turning it off

Set **Normal** in Home Assistant first, then `enable = false` in `[[Control]]`
and restart WeeWX. If WeeWX finds a state file at start-up it restores the
originals either way.

## Registers written

| Register | Setting | Hold | Hold + grid charge | Normal |
|---|---|---|---|---|
| 211 | Battery max discharge current (A) | 0 | 0 | original |
| 268–273 | Program 1–6 SOC target (%) | original | `grid_charge_soc` where not already | original |
| 274–279, bits 0–1 | Program 1–6 charge source | original | *grid* where not already | original |
