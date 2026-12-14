# Edge AI-Based Tree Smuggling Detection System for Forest Using LoRa

A two-tier Edge AI system for detecting illegal tree felling in forests. Cheap
solar-powered **Pico sensor nodes** listen for chainsaw/axe vibration and report
over **LoRa (433 MHz)**. A **Raspberry Pi gateway** captures a camera burst,
classifies it with a TFLite model, and sends an **SMS via SIM800L**, an optional
webhook, and a live snapshot dashboard.

`LoRa` in the title is the long-range radio link. The vision model is trained
with transfer learning (MobileNetV3-Small); a LoRA/PEFT adapter can be layered
on later without changing the radio link.

## How it works

```
   Pico node (remote)                          Pi 3B gateway (base)
 ┌────────────────────┐                     ┌──────────────────────────┐
 │ SW-18010P vibration│──┐                  │ Ra-02 RX                 │
 │  pulse counting    │  │  LoRa 433 MHz    │   │                      │
 │ Ra-02 TX ──────────┼──┴──────────────────►   vibration trigger     │
 │ 12 V SLA + solar   │                     │   ↓                      │
 │ buck 5 V           │                     │ USB camera burst (4 fr)  │
 └────────────────────┘                     │   ↓                      │
                                            │ TFLite classifier        │
                                            │   ↓ confirmed?           │
                                            │ snapshot + SQLite        │
                                            │   ├─► SIM800L SMS        │
                                            │   ├─► HTTP webhook       │
                                            │   └─► LAN dashboard      │
                                            └──────────────────────────┘
```

1. The vibration switch on the Pico produces pulses. A debounced counter fires
   when enough pulses occur in consecutive one-second windows (wind and rain
   usually stay below the threshold).
2. The Pico sends a compact JSON `VIB` packet, twice, with battery voltage.
   Heartbeats go out every 15 minutes.
3. The gateway de-duplicates packets, stores the vibration event, and captures a
   short burst of camera frames.
4. Each frame is classified. Several matching frames, or one very confident
   frame, confirm `logging`. A snapshot is saved as evidence.
5. The SMS/webhook alert is rate-limited per node so one event cannot flood the
   ranger's phone.

## Hardware

| Part | Role |
|---|---|
| Raspberry Pi 3B | Gateway: LoRa RX, camera, TFLite inference, dashboard |
| Ra-02 / SX1278 ×2 | 433 MHz link, one on the Pi, one on the Pico |
| Raspberry Pi Pico | Remote node: vibration sensor, LoRa TX, battery monitor |
| SW-18010P | Vibration/impact sensor (chainsaw, axe, vehicle) |
| USB camera | Visual confirmation at the gateway |
| SIM800L | SMS alerts (2G — check local network availability) |
| Buck converters | 12 V → 5 V 3 A (Pi), 4.0 V 2 A (SIM800L), 5 V 1 A (node) |
| 12 V SLA + solar + charge controller | Field power |
| 433 MHz antennas | ~17.3 cm quarter wave minimum; proper antennas preferred |

Full pin maps, power wiring, and assembly order: **[docs/HARDWARE.md](docs/HARDWARE.md)**.

## Repository layout

```
firmware/pico_node/      MicroPython node firmware + SX127x driver
src/                     Pi gateway (LoRa, camera, detector, alerts, dashboard)
training/                TFLite model training and export
scripts/                 Pi setup, dataset capture, LoRa link sniffer
tests/                   Unit tests for packets and filters
deploy/                  systemd unit
config.example.yaml      Copy to config.yaml (gitignored)
```

## Quick start

### 0. Demo with no hardware

```bash
python -m venv .venv && source .venv/bin/activate
pip install PyYAML numpy opencv-python-headless Flask   # minimal demo deps
python -m src.gateway --simulate
```

Open `http://localhost:5000/`. The simulator emits vibration packets; the vision
simulator returns `logging` about 65% of the time, so alerts and snapshots flow.

### 1. Train the classifier (laptop/desktop)

```bash
pip install -r requirements-train.txt
python scripts/collect_dataset.py --classes normal person logging
# aim for 300+ images per class, day/night, different sites
python training/train_classifier.py --data data/dataset --out models
```

Copy `models/tree_smuggling.tflite` and `models/labels.txt` to the Pi. The
detector expects raw 0-255 RGB input; preprocessing is inside the model.

### 2. Flash the Pico node

1. Hold BOOTSEL, plug in USB, copy the MicroPython UF2 for Pico.
2. Copy `firmware/pico_node/main.py`, `config.py`, `sx127x.py` to the Pico
   (Thonny, or `mpremote cp firmware/pico_node/* :`).
3. Edit `config.py`: unique `NODE_ID`, `BATTERY_DIVIDER`, sensor polarity,
   LoRa settings identical to `config.yaml`.
4. Reset. Check the REPL for `LoRa ready` and `Monitoring vibration`.

### 3. Set up the Pi gateway

```bash
bash scripts/setup_pi.sh
sudo raspi-config   # Serial Port -> login shell NO, hardware YES
cp config.example.yaml config.yaml
```

Edit `config.yaml`: add phone numbers, set `sms_enabled: true`, tune
`camera.motion_threshold` and `detector.threshold`. Wire the Ra-02, camera, and
SIM800L per `docs/HARDWARE.md`.

### 4. Run

```bash
source .venv/bin/activate
python scripts/lora_sniff.py          # verify packets arrive
python -m src.gateway                 # full gateway + dashboard
```

Install as a service:

```bash
sudo cp deploy/forest-guard.service /etc/systemd/system/
sudo systemctl enable --now forest-guard
journalctl -u forest-guard -f
```

## Configuration highlights

| Key | Meaning |
|---|---|
| `lora.frequency_mhz` | 433.0 for Ra-02; must match firmware |
| `lora.spreading_factor` | 9 default. 12 = best range, slower |
| `camera.motion_threshold` | Mean frame difference that triggers inference |
| `detector.threshold` | Per-frame confidence to count as a vote |
| `detector.high_confidence` | Single-frame confirmation |
| `detector.min_votes` | Frames needed in a burst, or votes within the window |
| `alerts.sms_enabled` / `phone_numbers` | SMS delivery |
| `alerts.cooldown_s` | Per-node alert rate limit |
| `alerts.low_battery_v` | 11.8 V for a 12 V pack; 3.4 V for 5 V nodes |

## Operating notes

- **Range:** SF9/125 kHz is typically 2-4 km line of sight; SF12 can reach
  8-10 km at the cost of airtime. Raise the antenna, keep it vertical, and use a
  proper 433 MHz antenna.
- **Power:** the Pico node averages tens of mA; a 12 V 7 Ah battery lasts weeks.
  The Pi gateway draws 3-6 W, so size solar and battery for at least 2 cloudy
  days (roughly a 20 W panel and 20-40 Ah pack).
- **2G sunset:** SIM800L needs a live 2G network. If your area has none, use the
  webhook over WiFi or forward alerts through the LoRa gateway to a ranger post.
- **Night detection:** a plain USB camera is poor in the dark. Add an IR
  illuminator or PIR-triggered floodlight, and include night frames in training.
- **False positives:** rain, wind, and animals move foliage. Calibrate the pulse
  threshold on site, keep the camera aimed at a trail/clearing, and rely on
  multi-frame confirmation.
- **Legal:** obtain forest department permission, follow local radio regulations
  for 433 MHz, and avoid photographing public areas beyond the deployment scope.

## Tests

```bash
pip install pytest
pytest -q
```
