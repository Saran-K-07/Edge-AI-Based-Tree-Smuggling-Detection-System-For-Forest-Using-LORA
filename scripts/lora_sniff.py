#!/usr/bin/env python3
"""Print LoRa packets received by the edge node radio (range / link testing).

    python scripts/lora_sniff.py --config config.yaml
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_config
from src.lora_link import LoraLink


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--seconds", type=float, default=0, help="0 = forever")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.simulate:
        cfg.simulate.lora = True
    link = LoraLink(cfg, simulate=bool(cfg.simulate.lora))
    link.start()
    print("listening for packets (Ctrl+C to stop)")
    deadline = time.monotonic() + args.seconds if args.seconds else None
    try:
        while deadline is None or time.monotonic() < deadline:
            packet = link.get(timeout=0.5)
            if packet is None:
                continue
            print(
                f"{time.strftime('%H:%M:%S')} {packet.node_id} {packet.kind} "
                f"seq={packet.seq} count={packet.count} "
                f"battery={packet.battery_v} rssi={packet.rssi} snr={packet.snr}"
            )
    except KeyboardInterrupt:
        pass
    finally:
        link.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
