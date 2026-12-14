#!/usr/bin/env python3
"""Send a TEST packet to the Pico base and wait for its ACK.

Use this to verify the LoRa link and SMS path before field deployment.

    python scripts/send_test_alert.py --config config.yaml
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_config
from src.lora_link import LoraLink
from src.packets import Packet


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--seq", type=int, default=1)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.simulate:
        cfg.simulate.lora = True
    link = LoraLink(cfg, simulate=bool(cfg.simulate.lora))
    link.start()
    packet = Packet(
        kind="TEST",
        node_id=cfg.node.node_id,
        seq=args.seq,
        uptime_s=0,
    )
    print(f"sending TEST seq={args.seq} to the base")
    link.send(packet)

    deadline = time.time() + args.timeout
    try:
        while time.time() < deadline:
            received = link.get(timeout=0.5)
            if (
                received is not None
                and received.kind == "ACK"
                and received.ack_seq == args.seq
            ):
                print(
                    f"ACK from {received.node_id}: "
                    f"sms={'sent' if received.ok else 'failed'}"
                )
                return 0
    finally:
        link.stop()
    print("no ACK received - check power, antenna and LoRa settings")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
