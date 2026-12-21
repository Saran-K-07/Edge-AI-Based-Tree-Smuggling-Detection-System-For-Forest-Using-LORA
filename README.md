# Edge AI-Based Tree Smuggling Detection System for Forest Using LoRa

A two-tier Edge AI system for detecting illegal tree felling. A **Raspberry Pi
3B edge node** watches a region with a camera, a vibration switch, and a sound
sensor, and runs a TFLite vision model. It reports confirmed activity over
**LoRa (433 MHz)** to a **Raspberry Pi Pico base station**, which sends an **SMS
via SIM800L** to rangers.

`LoRa` here is the long-range radio link. The vision model uses transfer
learning (MobileNetV3-Small); a LoRA/PEFT adapter can be layered on later
without changing the radio link.

## How it works

```
 Pi 3B edge node (covers a region)          Pico base station (ranger post)
 ┌──────────────────────────────┐          ┌──────────────────────────────┐
 │ USB camera ─┐                │          │ Ra-02 RX                     │
 │ SW-420     ─┼─► sensor fusion│          │   ↓                          │
 │ KY-037     ─┘       ↓        │  LoRa    │ duplicate check              │
 │              TFLite vision   │  433 MHz │   ↓                          │
 │                     ↓        ├─────────►│ SIM800L (UART) ─► SMS        │
 │              LoRa TX + ACK   │◄─────────┤ ACK (sent / failed)          │
 │ WiFi dashboard, snapshots    │          │ buzzer + LED                 │
 │ 12 V solar                   │          │ mains or solar               │
 └──────────────────────────────┘          └──────────────────────────────┘
```

1. Vibration pulses and sustained KY-037 sound activity open a short fusion
   window, so both sensors can describe the same event.
2. The Pi captures a burst of camera frames and classifies each one.
3. A single frame above `high_confidence`, several matching frames, or one
   matching frame backed by vibration/sound confirms `logging`.
4. The Pi stores a snapshot locally and sends a compact `ALERT` packet. It
   retries until the base acknowledges or the retry budget runs out.
5. The base de-duplicates the packet, sends the SMS, and ACKs with the SMS
   status. Retried packets are re-ACKed without sending a second SMS.
6. Images never cross LoRa. They stay on the Pi for the dashboard/SD card; the
   SMS is text only.

## Hardware

| Part | Role |
|---|---|
| Raspberry Pi 3B | Edge node: camera, sensors, TFLite inference, dashboard |
| USB camera | Visual confirmation at the watched trail/clearing |
| SW-420 | Vibration sensor (LM393 module DO or bare switch) on GPIO17 |
| KY-037 | Sound sensor, digital output (DO) on GPIO27 |
| Ra-02 / SX1278 ×2 | 433 MHz link, one on the Pi, one on the Pico |
| Raspberry Pi Pico | Base station: LoRa RX, SIM800L control, ACK |
| SIM800L | SMS alerts (2G — check local network availability) |
| Buck converters | 5 V 3 A (Pi), 5 V 1 A (Pico), 4.0 V 2 A (SIM800L) |
| 12 V SLA + solar + charge controller | Power for the Pi node and base |
| 433 MHz antennas | ~17.3 cm quarter wave minimum; proper antennas preferred |

Full pin maps, power wiring, and assembly order: **[docs/HARDWARE.md](docs/HARDWARE.md)**.

## Repository layout

```
firmware/pico_base/      MicroPython base: SX127x + SIM800L + ACK
src/                     Pi edge node: sensors, camera, detector, LoRa, dashboard
training/                TFLite model training and export
scripts/                 Pi setup, dataset capture, LoRa sniffer, TEST sender
tests/                   Unit tests for packets, fusion and ACK tracking
deploy/                  systemd unit
config.example.yaml      Copy to config.yaml (gitignored)
```

## Quick start

### 0. Demo with no hardware

```bash
python -m venv .venv && source .venv/bin/activate
pip install PyYAML numpy opencv-python-headless Flask
python -m src.node --simulate
```

Open `http://localhost:5000/`. Synthetic vibration and sound events fire every
30 s, the vision simulator returns `logging` about 70% of the time, and the
simulated base ACKs each alert so the dashboard shows `confirmed`.

### 1. Train the classifier (laptop/desktop)

```bash
pip install -r requirements-train.txt
python scripts/collect_dataset.py --classes normal person logging
# aim for 300+ images per class, day/night, different sites
python training/train_classifier.py --data data/dataset --out models
```

Copy `models/tree_smuggling.tflite` and `models/labels.txt` to the Pi. The
detector expects raw 0-255 RGB input; preprocessing is inside the model.

### 2. Flash the Pico base

1. Hold BOOTSEL, plug in USB, copy the MicroPython UF2 for Pico.
2. Edit `firmware/pico_base/config.py`: set `PHONE_NUMBERS`, and keep the LoRa
   settings identical to `config.yaml`.
3. Copy `main.py`, `config.py`, `sim800.py`, `sx127x.py` to the Pico.
4. Wire the Ra-02 and SIM800L per `docs/HARDWARE.md`, then reset.
5. Check the REPL for `LoRa ready`, `SIM registered`, and `monitoring`.

### 3. Set up the Pi node

```bash
bash scripts/setup_pi.sh
cp config.example.yaml config.yaml
```

Edit `config.yaml`: tune sensor thresholds and camera motion gate, optionally
set `alerts.webhook_url`, and keep the LoRa settings matching the base.

### 4. Verify the link and alert path

```bash
python scripts/send_test_alert.py     # TEST -> base -> SMS -> ACK
python scripts/lora_sniff.py          # watch packets and ACKs
python -m src.node                    # full node + dashboard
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
| `lora.frequency_mhz` | 433.0 for Ra-02; must match base firmware |
| `lora.spreading_factor` | 9 default. 12 = best range, slower |
| `sensors.vibration.threshold` | Pulses per second that count as an event |
| `sensors.vibration.active_ratio_threshold` | Share of a second DO must stay active (module output) |
| `sensors.sound.ratio_threshold` | Fraction of a second the KY-037 DO must be active |
| `sensors.debug` | Log raw per-second sensor stats for calibration |
| `sensors.fusion_delay_s` | Window that lets vibration + sound share one burst |
| `camera.motion_threshold` | Mean frame difference that triggers inference |
| `detector.threshold` | Per-frame confidence to count as a vote |
| `detector.high_confidence` | Single-frame confirmation |
| `detector.min_votes` | Frames needed in a burst, or votes within the window |
| `link.ack_timeout_s` / `link.retries` | LoRa alert delivery budget |
| `alerts.cooldown_s` | Per-node alert rate limit |
| `alerts.alert_unconfirmed` | Also send low-confidence/sensor-only alerts |

## Operating notes

- **Camera coverage:** one camera watches a trail or clearing, roughly 50-100 m
  in daylight. Vibration and sound extend the detection radius; position the
  camera at a choke point.
- **Sound sensor:** the KY-037 comparator potentiometer sets sensitivity. The Pi
  has no ADC, so only the digital `DO` output is used. A sustained chainsaw
  produces a high duty cycle; wind and rain usually do not.
- **Vibration sensor:** the SW-420 either as a bare 2-pin switch or as the
  common LM393 module. The module's `DO` typically idles high and goes low
  while vibrating; set `active_low: false` if yours pulses high instead. The
  node counts edges and also checks how long `DO` stays active, covering both
  styles. Set `sensors.debug: true` to log raw pulse/ratio values while tuning.
- **Range:** SF9/125 kHz is typically 2-4 km line of sight; SF12 can reach
  8-10 km at the cost of airtime. Keep antennas vertical and clear.
- **Power:** the Pi node draws 3.5-6 W continuously, so plan a 60-100 W panel
  and 40-60 Ah battery for 2-3 cloudy days. The Pico base averages under 1 W
  with 2 A SIM800L peaks.
- **2G sunset:** SIM800L needs a live 2G network. If your area has none, add a
  WiFi/4G base board later; the LoRa packet format stays the same.
- **Night detection:** a plain USB camera is poor in the dark. Add an IR
  illuminator and include night frames in training.
- **Legal:** obtain forest department permission, follow local radio
  regulations for 433 MHz, and keep the deployment scope documented.

## Tests

```bash
pip install pytest
pytest -q
```
