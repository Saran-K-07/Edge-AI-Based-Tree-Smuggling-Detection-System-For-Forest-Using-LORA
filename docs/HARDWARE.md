# Hardware Build Guide

This document covers the physical build: power distribution, pin maps, sensor
calibration, and the bench test sequence. Read it fully before connecting the
12 V pack.

> **Safety:** a 12 V SLA battery can deliver hundreds of amps into a short.
> Fuse every branch, connect the fuse at the battery positive terminal, and
> never work on wiring with the pack connected.

## 1. System topology

```
                 12 V SLA battery (fused)
                    │
        ┌───────────┼───────────────────────────────┐
        │           │                               │
   charge controller                     ┌──────────┴──────────┐
        ▲                                │  buck 5.1 V / 3 A   │
   solar panel                           └──────────┬──────────┘
                                                     │
                                          Pi 3B (micro-USB power)
                                          ├── USB camera
                                          ├── Ra-02 (3.3 V)
                                          └── SIM800L ← buck 4.0 V / 2 A

   Remote node (separate enclosure):
   12 V pack ── buck 5 V / 1 A ── Pico VSYS
                             ├── Ra-02 (3.3 V from Pico)
                             ├── SW-18010P (GP15)
                             └── battery divider (GP26)
```

Use separate buck converters for the Pi and the SIM800L. The SIM800L draws
2 A bursts during transmission; sharing a rail with the Pi will brown out both.

## 2. LoRa radio settings

Both ends must match exactly:

| Setting | Value |
|---|---|
| Frequency | 433.0 MHz |
| Spreading factor | 9 |
| Bandwidth | 125 kHz |
| Coding rate | 4/5 |
| Sync word | 0x12 (private) |
| CRC | on |
| Preamble | 8 |

Ra-02 is **3.3 V only**. Never feed 5 V to VCC or logic pins. Fit the antenna
before transmitting — transmitting without one can damage the PA.

## 3. Pico node wiring

### 3.1 Ra-02 → Pico

| Ra-02 | Pico pin | GPIO |
|---|---|---|
| 3.3V | 36 (3V3 OUT) | — |
| GND | 38 (GND) | — |
| SCK | 4 | GP2 |
| MOSI | 5 | GP3 |
| MISO | 6 | GP4 |
| NSS | 7 | GP5 |
| RESET | 9 | GP6 |
| DIO0 | 10 | GP7 (optional, not used) |
| ANT | — | 433 MHz antenna |

Add a 100 µF electrolytic + 100 nF ceramic across 3.3 V/GND near the Ra-02 if
the link resets during transmit.

### 3.2 Vibration sensor (SW-18010P)

Bare switch:

```
SW-18010P leg 1 ──── GND
SW-18010P leg 2 ──── GP15 (pin 20), internal pull-up enabled
```

Each shock closes the switch and pulls GP15 low. Set `SENSOR_ACTIVE_LOW = True`,
`SENSOR_PULL = "up"`.

Comparator module (LM393, adjustable sensitivity): `VCC → 3V3`, `GND → GND`,
`DO → GP15`, `SENSOR_ACTIVE_LOW = False`, `SENSOR_PULL = "down"`.

Mount the sensor rigidly to the trunk or a post — not to loose foliage, which
will produce constant false pulses in wind.

### 3.3 Battery sense (12 V pack)

```
12 V+ ── 10 kΩ ──┬── GP26 / ADC0 (pin 31)
                 │
               2.7 kΩ
                 │
                GND
```

Ratio = (10 + 2.7) / 2.7 = **4.70**, so 14.4 V reads 3.06 V at the ADC. Set
`BATTERY_ADC_PIN = 26`, `BATTERY_DIVIDER = 4.70`. Add a 100 nF cap from GP26 to
GND. If you measure Pico VSYS instead, set pin 3 and divider 3.0.

### 3.4 Node power

`12 V+ → buck (5 V) → VSYS (pin 39)`, `12 V− → GND`. Do not feed the 3V3 pin.
Set the buck to 5.0 V before connecting the Pico and verify with a meter.

## 4. Pi gateway wiring

### 4.1 Ra-02 → Raspberry Pi 3B

| Ra-02 | Pi physical pin | Pi GPIO |
|---|---|---|
| 3.3V | 1 (3V3) | — |
| GND | 6 (GND) | — |
| SCK | 23 | GPIO11 / SCLK |
| MOSI | 19 | GPIO10 / MOSI |
| MISO | 21 | GPIO9 / MISO |
| NSS | 24 | GPIO8 / CE0 |
| RESET | 22 | GPIO25 |
| DIO0 | 18 | GPIO24 (optional) |
| ANT | — | 433 MHz antenna |

The driver polls IRQ flags, so DIO0 does not need to be connected.

### 4.2 SIM800L → Pi

| SIM800L | Connection |
|---|---|
| VCC | Buck output set to **4.0 V**, 2 A capable |
| GND | Common ground (buck negative, Pi GND) |
| TXD | Pi pin 10 (GPIO15 / RXD) |
| RXD | Pi pin 8 (GPIO14 / TXD) through a divider: 1 kΩ series, 2 kΩ to GND |

Add a 1000 µF low-ESR capacitor across VCC/GND at the SIM800L, plus 100 nF.
Place the antenna away from the Pi and camera. Keep the SIM card tray accessible.

Enable the UART:

```bash
sudo raspi-config
# Interface Options -> Serial Port
#   login shell over serial: No
#   serial port hardware:   Yes
```

Verify with `ls -l /dev/serial0` and a terminal at 9600 baud (`minicom -D /dev/serial0`),
then send `AT` — expect `OK`.

### 4.3 Camera

Any UVC USB camera works. Plug it into the Pi and check `ls /dev/video0`.
Use `camera.index: 0` in `config.yaml`; run `v4l2-ctl --list-devices` if there
are several. Mount the camera 2-3 m high, angled down a trail or clearing.

### 4.4 Pi power

Preferred: 5.1 V / 3 A buck into the Pi micro-USB power port. If you feed the
5 V GPIO pins instead, fuse the feed and never back-feed the micro-USB at the
same time. The Pi 3B alone idles around 3.5 W and reaches 5-6 W with camera and
inference.

## 5. Power budget and solar sizing

| Load | Average | Peak |
|---|---|---|
| Pico node (LoRa idle + sensor) | 0.10-0.15 W | 0.6 W during TX |
| Pi 3B + camera + inference | 3.5-6 W | 7 W |
| SIM800L (registered, idle) | ~0.08 W | 8 W during TX |

**Pico node:** ~3 Wh/day. A 5 W panel and 7 Ah 12 V battery give weeks of
autonomy.

**Pi gateway:** ~100-145 Wh/day. Plan a **60-100 W panel and a 40-60 Ah 12 V
battery** for 2-3 cloudy days. If that is too large, duty-cycle the gateway
(power it only during high-risk hours) or move to a Pi Zero 2 W later.

Use an MPPT or PWM charge controller rated above the panel current, and a low
voltage disconnect to protect the battery from deep discharge.

## 6. Calibration

### 6.1 Vibration threshold

1. Open the Pico REPL and watch the pulse count with the node installed.
2. Leave it for 10 minutes in normal wind. Note the highest per-second count.
3. Trigger it the way a real threat would (tap the trunk rhythmically, run a
   small saw nearby) and note the counts.
4. Set `VIB_THRESHOLD` roughly midway, and require `VIB_WINDOWS = 2` consecutive
   seconds. Raise the threshold in windy sites.

### 6.2 Camera motion gate

Run the gateway and watch `[vision]` lines. `camera.motion_threshold` is the mean
absolute difference on a 64×64 grayscale frame. Indoor scenes may need 2-4;
windy forest scenes often need 8-15. Too low means constant inference; too high
means missed events.

### 6.3 Detector threshold

Start with `detector.threshold: 0.70`, `high_confidence: 0.90`,
`min_votes: 3`. Review the `suspect` events in the dashboard for a week. If
false positives dominate, raise the threshold and require more votes; if real
events are missed, lower them. Retrain with site-specific negatives (wind,
animals, rangers walking past).

## 7. Bench test sequence

1. **Radio only:** Pico running firmware, Pi running
   `python scripts/lora_sniff.py`. Tap the sensor; expect `N1 VIB ...`.
2. **Range:** walk the node away with heartbeats every 15 min (or temporarily
   lower `HEARTBEAT_INTERVAL_S` to 60) and log RSSI/SNR. RSSI above −120 dBm
   and SNR above −7 dB usually decode.
3. **Camera:** `python -m src.gateway --simulate-lora` and walk in front of the
   camera. Check motion scores and snapshots under `data/events/`.
4. **Model:** run the classifier on known images before field deployment;
   confirm `models/labels.txt` order matches the output.
5. **SMS:** with the SIM registered, run the gateway and force a detection;
   confirm the SMS arrives. Watch SIM800L voltage with a meter during TX.
6. **Power:** measure each rail under load (Pi boot + inference + SMS burst),
   then run a 24 h soak with the dashboard open.

## 8. Enclosure and field install

- IP65 enclosures with cable glands; desiccant packs; conformal coat the Pico.
- Antenna outside the metal enclosure, vertical, with a short coax run.
- Camera behind a clear window; add a hood to keep rain off the lens.
- Stake the node to a trunk at chest height, sensor rigidly coupled.
- Label each node with its `NODE_ID`; record GPS coordinates.
- Bring a spare Pico, LoRa module, fuse, and battery for service visits.

## 9. Bill of materials (per deployment)

| Item | Qty | Notes |
|---|---|---|
| Raspberry Pi 3B + SD card | 1 | Gateway |
| Raspberry Pi Pico | 1+ | One per monitoring point |
| Ra-02 SX1278 433 MHz | 2 | One per end; spares recommended |
| SW-18010P | 1+ | Per node |
| USB camera | 1 | Gateway |
| SIM800L | 1 | Gateway, 2G |
| Buck converter 5 V 3 A | 1 | Pi |
| Buck converter 4 V 2 A | 1 | SIM800L |
| Buck converter 5 V 1 A | 1+ | Node |
| 12 V SLA 40-60 Ah | 1 | Gateway site |
| 12 V SLA 7 Ah | 1+ | Node sites |
| Solar panel 60-100 W | 1 | Gateway |
| Solar panel 5-10 W | 1+ | Nodes |
| Charge controller, fuses, enclosure, antenna, cabling | — | |
