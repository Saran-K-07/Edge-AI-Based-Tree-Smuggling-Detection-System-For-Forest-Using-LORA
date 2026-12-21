# Hardware Build Guide

This document covers the physical build: power distribution, pin maps, sensor
calibration, and the bench test sequence.

> **Safety:** a 12 V SLA battery can deliver hundreds of amps into a short.
> Fuse every branch at the battery positive terminal and never work on wiring
> with the pack connected.

## 1. System topology

```
 Pi 3B edge node (region)                     Pico base (ranger post)
 ┌──────────────────────────────┐             ┌──────────────────────────────┐
 │ USB camera                   │             │ Ra-02 RX                     │
 │ SW-420 DO  -> GPIO17         │   433 MHz   │   ↓                          │
 │ KY-037 DO  -> GPIO27         │  ┌────────┐ │ SIM800L (UART0) -> SMS       │
 │ Ra-02 TX/RX <────────────────┼──┤ LoRa   ├─┼─> ACK back to node          │
 │ 12 V -> 5.1 V buck -> Pi     │  └────────┘ │ 5 V buck / USB + 4 V SIM buck│
 └──────────────────────────────┘             └──────────────────────────────┘
```

The Pi does the sensing and AI; the Pico is an always-on, low-power SMS relay.
Keep the base at a ranger post with reliable power and 2G coverage.

## 2. LoRa settings (both ends)

| Setting | Value |
|---|---|
| Frequency | 433.0 MHz |
| Spreading factor | 9 |
| Bandwidth | 125 kHz |
| Coding rate | 4/5 |
| Sync word | 0x12 (private) |
| CRC | on |
| Preamble | 8 |
| TX power | 17 dBm |

Ra-02 is **3.3 V only**. Never feed 5 V to VCC or logic pins. Fit the antenna
before transmitting.

## 3. Pi edge node wiring

### 3.1 Ra-02 → Raspberry Pi 3B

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

Add 100 µF + 100 nF across the Ra-02 3.3 V/GND pins near the module. The driver
polls IRQ flags, so DIO0 is not required.

### 3.2 Vibration sensor (SW-420)

The SW-420 comes in two forms. Both work with `pin: D17`; pick the wiring that
matches your part.

**LM393 comparator module** (most common: 3 pins, sensitivity potentiometer):

| SW-420 module | Pi pin |
|---|---|
| VCC | 1 or 17 (3V3) — power at 3.3 V so DO is Pi-safe |
| GND | 6 (GND) |
| DO  | GPIO17 (pin 11) |

Turn the potentiometer until the module LED is off at rest. The common boards
pull `DO` low while vibrating, so keep `active_low: true`; if yours idles low
and pulses high, set `active_low: false`. Confirm with `sensors.debug: true`.

**Bare 2-pin switch:**

```
SW-420 leg 1 ──── GND
SW-420 leg 2 ──── GPIO17 (pin 11), internal pull-up
```

Add a 100 nF capacitor from GPIO17 to GND for contact debounce. The switch is
passive, so GPIO17 never sees more than 3.3 V. Keep `active_low: true`.

The node counts edges per second and also measures the share of each second the
input is active (`active_ratio_threshold`), so both a chattering bare switch and
a module whose output stays asserted trigger reliably.

Mount the sensor rigidly to the trunk, post, or fence the node protects — not to
loose branches.

### 3.3 Sound sensor (KY-037)

The KY-037 has an analog output (`AO`) and a comparator digital output (`DO`).
The Pi 3B has no ADC, so use `DO`:

| KY-037 | Pi pin |
|---|---|
| VCC | 1 or 17 (3V3) — powering at 3.3 V keeps DO at a safe level |
| GND | 9 (GND) |
| DO  | GPIO27 (pin 13) |
| AO  | not connected (Pi has no ADC) |

Turn the potentiometer until the module's DO LED is off in ambient forest noise,
then let the node's `ratio_threshold` handle the rest. `active_high` is true for
the common LM393 boards. If your board's DO idles high, set `active_high: false`.

Sampling the digital output at 200 Hz and measuring the active fraction is more
useful than an analog envelope: a chainsaw produces sustained high energy,
while a single twig snap does not.

### 3.4 Camera

Any UVC USB camera works. Plug it in and check `ls /dev/video0`. Aim it down a
trail or clearing at 2-3 m height. A plain camera is poor at night; add an IR
illuminator if you need 24 h coverage.

### 3.5 Node power

Preferred: 5.1 V / 3 A buck into the Pi micro-USB power port. If you feed the
5 V GPIO pins instead, fuse the feed and never back-feed micro-USB at the same
time. The Pi 3B idles near 3.5 W and reaches 5-6 W with camera and inference.

## 4. Pico base wiring

### 4.1 Ra-02 → Pico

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

### 4.2 SIM800L → Pico

| SIM800L | Connection |
|---|---|
| VCC | Dedicated buck set to **4.0 V**, 2 A capable |
| GND | Common ground with the Pico |
| TXD | Pico GP1 (UART0 RX) |
| RXD | Pico GP0 (UART0 TX) through a divider: 1 kΩ series, 2 kΩ to GND |
| ANT | GSM antenna, away from the LoRa antenna |

Add a **1000 µF low-ESR** capacitor plus 100 nF across VCC/GND at the module.
The SIM800L draws 2 A bursts; without the capacitor and a stiff supply it will
brown out, reset, or fail to register. Never power it from the Pico 3V3 pin or
USB alone.

### 4.3 Buzzer and LED

```
GP15 ── 1 kΩ ── base of 2N2222 ── buzzer ── 5 V (or 3.3 V)
                                 emitter ── GND
                                 flyback diode across the buzzer
```

A small piezo buzzer can be driven directly from GP15 through 100 Ω; use the
transistor for a magnetic buzzer or a louder unit.

`GP25 ── 330 Ω ── LED ── GND` for status.

### 4.4 Base power

The base is usually at a post with mains or a larger solar setup:

- 5 V 2 A adapter → Pico VSYS (pin 39), or USB.
- Separate 4.0 V 2 A buck → SIM800L.
- Common ground between both supplies.

Optionally add a 12 V 7 Ah battery + 10 W panel for a standalone base; the Pico
and modem average well under 1 W between SMS bursts.

## 5. Power budget and solar sizing

| Load | Average | Peak |
|---|---|---|
| Pi 3B + camera + inference | 3.5-6 W | 7 W |
| Pico base | ~0.1 W | 0.15 W |
| SIM800L (registered) | ~0.1 W | 8 W during SMS |

**Pi node:** 100-145 Wh/day. Plan a **60-100 W panel and a 40-60 Ah 12 V
battery** for 2-3 cloudy days. Use an MPPT/PWM controller above the panel
current and a low-voltage disconnect.

**Base:** mains is simplest. On solar, a 10 W panel and 7 Ah battery are ample.

If the Pi node power budget is too large, duty-cycle it (run only during
high-risk hours) or move to a Pi Zero 2 W later.

## 6. Calibration

### 6.1 Vibration

1. Install the node with `sensors.debug: true` and open the Pi log.
2. Leave it for 10 minutes in normal wind; note the highest pulses/s and active
   ratio.
3. Tap the trunk rhythmically and note the same numbers.
4. Set `sensors.vibration.threshold` (pulses/s) and
   `sensors.vibration.active_ratio_threshold` (share of a second active) between
   the two, keep `windows: 2`, and raise them in windy sites.

### 6.2 Sound (KY-037)

1. In ambient conditions, turn the pot until the DO LED just turns off.
2. Run a saw or play a chainsaw recording at realistic distance.
3. Observe the duty ratio in the log. Set `ratio_threshold` between ambient and
   saw values (start at 0.35), with `windows: 2`.
4. If the board idles high, set `active_high: false`.

### 6.3 Fusion and cooldowns

`sensors.fusion_delay_s: 0.8` lets vibration and sound join one burst.
`sensors.trigger_cooldown_s: 30` prevents repeat bursts. `alerts.cooldown_s`
limits SMS to one per 3 minutes per node.

### 6.4 Vision thresholds

Start with `detector.threshold: 0.70`, `high_confidence: 0.90`,
`min_votes: 3`. With vibration or sound present, a single frame above threshold
confirms; without sensors, three votes or one high-confidence frame are needed.
Review `suspect` events for a week and retrain with site negatives.

## 7. Bench test sequence

1. **Rails:** set the 5.1 V and 4.0 V bucks with no load, then measure under load.
2. **Base boot:** Pico REPL should print `LoRa ready`, `SIM registered`,
   `monitoring`. Send `AT` from a serial terminal if registration fails.
3. **Link + SMS:** from the Pi, `python scripts/send_test_alert.py`. The base
   should send an SMS and the script should print `ACK ... sms=sent`.
4. **Sensors:** run `python -m src.node --simulate-vision` with real sensors.
   Tap the switch and clap near the KY-037; watch `[sensor]` lines.
5. **Camera/model:** use `--simulate-sensors` and walk in front of the camera;
   confirm snapshots under `data/events/` and correct labels.
6. **End to end:** trigger both sensors; expect an SMS, `ACK confirmed` in the
   Pi log, and a `detection` row with `Link = confirmed` in the dashboard.
7. **Soak:** 24 h power test, then 3 cloudy days on solar.

## 8. Enclosure and field install

- IP65 enclosures, cable glands, desiccant; conformal coat the Pico.
- LoRa and GSM antennas outside the enclosure, vertical, separated by at least
  30 cm. Do not coil excess coax.
- Camera behind a clear window with a rain hood.
- Mount the Pi node with the camera at a choke point and the vibration switch
  rigidly coupled to what it protects.
- Label the node with its `NODE_ID` and record GPS coordinates.
- Bring a spare Pico, Ra-02, fuse, and SIM for service visits.

## 9. Bill of materials (one node + base)

| Item | Qty | Notes |
|---|---|---|
| Raspberry Pi 3B + SD card | 1 | Edge node |
| USB camera | 1 | Edge node |
| SW-420 | 1 | Vibration (module DO or bare switch) |
| KY-037 | 1 | Sound, DO output |
| Raspberry Pi Pico | 1 | Base station |
| Ra-02 SX1278 433 MHz | 2 | One per end |
| SIM800L + SIM | 1 | Base, 2G |
| Buck converter 5 V 3 A | 1 | Pi |
| Buck converter 4 V 2 A | 1 | SIM800L |
| Buck converter 5 V 1 A | 1 | Pico base |
| 12 V SLA 40-60 Ah | 1 | Pi node site |
| Solar panel 60-100 W + controller | 1 | Pi node site |
| 1000 µF capacitor, 1 kΩ/2 kΩ resistors, 2N2222, buzzer, LED | — | Base |
| 100 nF capacitors, enclosure, fuses, antennas, cabling | — | Both |
