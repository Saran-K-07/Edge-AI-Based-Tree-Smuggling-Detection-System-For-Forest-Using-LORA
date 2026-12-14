#!/usr/bin/env python3
"""Capture labelled frames for the training dataset.

Interactive (laptop with display):
    python scripts/collect_dataset.py --classes normal person logging

Headless (Pi over SSH):
    python scripts/collect_dataset.py --label logging --interval 1.0 --count 200

Frames are written to data/dataset/<class>/<timestamp>.jpg.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="data/dataset")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--classes", nargs="+", default=["normal", "person", "logging"])
    parser.add_argument("--label", help="headless mode: save everything to this class")
    parser.add_argument("--interval", type=float, default=1.0, help="headless save interval")
    parser.add_argument("--count", type=int, default=200, help="headless frame limit")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    out_root = Path(args.out)
    for name in args.classes:
        (out_root / name).mkdir(parents=True, exist_ok=True)

    capture = cv2.VideoCapture(args.camera)
    if not capture.isOpened():
        raise SystemExit(f"cannot open camera {args.camera}")
    capture.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    capture.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)

    if args.label:
        return headless(capture, out_root, args.label, args.interval, args.count)
    return interactive(capture, out_root, args.classes)


def save(frame, out_root: Path, label: str) -> Path:
    folder = out_root / label
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000}.jpg"
    cv2.imwrite(str(path), frame)
    return path


def headless(capture, out_root: Path, label: str, interval: float, count: int) -> int:
    saved = 0
    while saved < count:
        ok, frame = capture.read()
        if not ok:
            break
        path = save(frame, out_root, label)
        saved += 1
        print(f"[{saved}/{count}] {path}")
        time.sleep(interval)
    capture.release()
    return 0


def interactive(capture, out_root: Path, classes: list[str]) -> int:
    print("Keys:")
    for index, name in enumerate(classes, start=1):
        print(f"  {index} -> {name}")
    print("  q -> quit")
    saved = 0
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        preview = frame.copy()
        cv2.putText(
            preview,
            f"saved={saved} | 1-{len(classes)} label, q quit",
            (12, 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 0),
            2,
        )
        cv2.imshow("collect_dataset", preview)
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        if ord("1") <= key < ord("1") + len(classes):
            label = classes[key - ord("1")]
            path = save(frame, out_root, label)
            saved += 1
            print(f"saved {label}: {path}")
    capture.release()
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
