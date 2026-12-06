# Hardware and wiring

This project talks to the inverter directly over its **RS485 Modbus RTU**
monitoring port, the same way Solar Assistant does. No cloud, no WiFi dongle
and no MQTT broker are involved.

## What you need

| Item | Notes |
|---|---|
| USB to RS485 adapter | Any adapter based on FTDI, CH340/CH341 or CP210x chips works with Linux. Adapters with screw terminals make custom wiring easy. |
| RJ45 cable | Must use the Deye/Sunsynk pinout below. Generic "USB to RS485 RJ45" cables are usually wired differently and **will not work** unless they state Deye/Sunsynk support. |
| Linux host | Raspberry Pi or any Linux machine. It must be within RS485 cable reach of the inverter. |

## RJ45 pinout (single-phase Sunsynk / Deye hybrids)

| RJ45 pin | Signal |
|---|---|
| 1 | RS485-B (−) |
| 2 | RS485-A (+) |
| 3 | GND (optional, recommended) |
| 4–8 | not connected |

To count pins, hold the plug with the clip underneath, the gold contacts on
top and the cable towards you: pin 1 is on the left (standard T568 numbering). Use one twisted pair for A and B (e.g. orange and
orange/white).

> **Check your model.** A few models (for example the Sunsynk LifeLynk
> all-in-one) put RS485 on pins 4 and 5 instead. Solar Assistant's
> per-model help pages
> (`https://solar-assistant.io/help/inverters/...`) show the pinout and the
> port location for each model and are an excellent reference.

## Which port?

* On most single-phase models the RS485 monitoring port is **inside the
  inverter**, near the battery/BMS ports. Labelling varies between models
  (RS485, Modbus, Meter-485...).
* Some models use a **"2-in-1" BMS port** that carries RS485 (pins 1–2) and
  battery CAN (pins 4–5) at the same time. If your battery uses that port,
  use a splitter and make sure the battery side carries **only the CAN
  pins**. If RS485 pins also reach the battery, monitoring often fails.
* Parallel systems: each inverter needs its own cable and adapter.

## Inverter settings

* **Modbus ID**: in the inverter menu under *Advanced → Parallel → Modbus SN*.
  The factory default is often `0`. Set it to `1`; Solar Assistant
  recommends this because ID 0 produces frequent CRC errors. Use the same
  number in this project's `modbus_id` setting.
* Communication runs at **9600 baud, 8 data bits, no parity, 1 stop bit**
  (9600 8N1). This is fixed on the inverter side.

## One reader per port

Only one program can own the RS485 port at a time. Unplug or disable Solar
Assistant, ESPHome or any other Modbus reader on the same port before using
this project. A Solarman WiFi stick uses a different port and can stay
connected.

## Stable device names

USB serial adapters can change between `/dev/ttyUSB0` and `/dev/ttyUSB1`
across reboots. Use the permanent name instead:

```bash
ls -l /dev/serial/by-id/
# usb-FTDI_FT232R_USB_UART_A10KXYZ-if00-port0 -> ../../ttyUSB0
```

and configure `port = /dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10KXYZ-if00-port0`.

## Permissions

The user that runs the software must be allowed to open the serial port.
On Debian, Raspberry Pi OS and Ubuntu that means membership of the `dialout`
group:

```bash
ls -l /dev/ttyUSB0          # shows the owning group, usually dialout
sudo usermod -aG dialout <user>
```

Log out and back in (or restart the service) for the change to take effect.

## Cable length

RS485 is designed for long runs: hundreds of metres of twisted pair are fine
at 9600 baud. For runs over about 10 m use proper twisted-pair cable (Cat5e
or better). If the adapter has a 120 Ω termination resistor option, enable
it on long runs.
