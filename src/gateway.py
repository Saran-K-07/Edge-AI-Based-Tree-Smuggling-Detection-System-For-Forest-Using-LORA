"""Gateway orchestrator: LoRa triggers -> camera burst -> TFLite -> SMS.

Flow
----
1. A Pico node feels vibration and sends a LoRa packet.
2. The camera captures a short burst of frames.
3. Each frame is classified; several matching frames (or one very confident
   frame) confirm illegal logging activity.
4. A snapshot is stored, the event is written to SQLite, and an SMS/webhook
   alert is queued. The LAN dashboard shows everything.

Run with:  python -m src.gateway --config config.yaml
Demo mode: python -m src.gateway --simulate
"""
from __future__ import annotations

import argparse
import random
import signal
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import cv2

from .alerter import Alerter
from .camera import Camera
from .config import load_config, resolve
from .dashboard import start_dashboard
from .detector import Detector, Prediction
from .events import EventStore
from .filters import Cooldown, VoteBuffer
from .lora_link import LoraLink
from .packets import Packet, SeqDeduper


class Gateway:
    def __init__(self, cfg, logger=print):
        self.cfg = cfg
        self.log = logger
        self.stop_event = False

        self.store = EventStore(
            resolve(cfg.storage.db_path), resolve(cfg.storage.snapshot_dir)
        )
        self.snapshot_dir = resolve(cfg.storage.snapshot_dir)
        self.lora = LoraLink(cfg, simulate=bool(cfg.simulate.lora), logger=logger)
        self.camera = Camera(cfg, simulate=False, logger=logger)
        self.detector = Detector(cfg, logger=logger)
        self.alerter = Alerter(cfg, logger=logger)

        self.dedup = SeqDeduper(window_s=60)
        self.votes = VoteBuffer(
            window_s=float(cfg.detector.vote_window_s),
            min_votes=int(cfg.detector.min_votes),
        )
        self.node_cooldown = Cooldown(float(cfg.alerts.cooldown_s))
        self.alert_cooldown = Cooldown(float(cfg.alerts.cooldown_s))
        self.low_battery_cooldown = Cooldown(
            float(cfg.alerts.low_battery_cooldown_s)
        )

        self._pending_triggers: list[Packet] = []
        self._last_periodic = 0.0
        self._last_stats = time.monotonic()
        self._last_battery: dict[str, float] = {}
        self._rng = random.Random(7)
        self.counters = defaultdict(int)

        self._simulate_vision = bool(cfg.simulate.vision)

    # --------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.log("=" * 62)
        self.log(" Forest Guard - Edge AI tree-smuggling detection gateway")
        self.log(f" camera : index {self.cfg.camera.index} @ "
                 f"{self.cfg.camera.width}x{self.cfg.camera.height}")
        self.log(f" model  : {'loaded' if self.detector.available else 'motion-only'}")
        self.log(f" lora   : {'SIMULATED' if self.lora.simulate else 'SX1278'} "
                 f"@ {self.cfg.lora.frequency_mhz} MHz")
        sms = self.cfg.alerts.sms_enabled and bool(self.cfg.alerts.phone_numbers)
        self.log(f" sms    : {'enabled' if sms else 'disabled'}"
                 f" | webhook: {'yes' if self.cfg.alerts.webhook_url else 'no'}")
        self.log("=" * 62)
        self.lora.start()
        self.camera.start()
        if self.cfg.dashboard.enabled:
            start_dashboard(self.cfg, self.store)
            self.log(f"[dashboard] http://<pi-ip>:{self.cfg.dashboard.port}/")

    def stop(self) -> None:
        self.stop_event = True
        self.lora.stop()
        self.camera.stop()
        self.alerter.close()

    # -------------------------------------------------------------------- loop
    def run(self) -> None:
        self.start()
        try:
            while not self.stop_event:
                self._drain_lora()
                self._process_trigger()
                self._periodic_vision()
                self._log_stats()
                time.sleep(0.05)
        except KeyboardInterrupt:
            self.log("\n[gateway] stopping")
        finally:
            self.stop()

    def _drain_lora(self) -> None:
        while True:
            packet = self.lora.get(timeout=0.05)
            if packet is None:
                break
            self._handle_packet(packet)

    def _process_trigger(self) -> None:
        if not self._pending_triggers:
            return
        packet = self._pending_triggers.pop(0)
        self._run_burst(packet)

    def _periodic_vision(self) -> None:
        now = time.monotonic()
        interval = float(self.cfg.vision.periodic_interval_s)
        if now - self._last_periodic < interval:
            return
        self._last_periodic = now

        frame = self.camera.read()
        if frame is None:
            return
        if self.camera.motion < float(self.cfg.camera.motion_threshold):
            self.counters["periodic_skipped"] += 1
            return

        self.counters["periodic_frames"] += 1
        prediction = self._classify(frame)
        if prediction is None or prediction.score < float(self.cfg.detector.threshold):
            return

        label = prediction.label
        if label not in self.cfg.detector.alert_classes:
            self.log(f"[vision] observed '{label}' {prediction.score:.2f} (no alert)")
            return

        votes = self.votes.add(label)
        self.log(f"[vision] vote '{label}' {prediction.score:.2f} ({votes}/"
                 f"{self.cfg.detector.min_votes})")
        if self.votes.consume(label):
            self._record_detection(
                label=label,
                score=prediction.score,
                frame=frame,
                node_id=self.cfg.gateway.node_id,
                confirmed=True,
                meta={"source": "periodic", "votes": votes},
            )

    # ---------------------------------------------------------------- packets
    def _handle_packet(self, packet: Packet) -> None:
        if self.dedup.is_duplicate(packet):
            self.counters["duplicates"] += 1
            return
        self.counters["packets"] += 1
        self.counters[f"packet_{packet.kind.lower()}"] += 1
        if packet.battery_v is not None:
            self._last_battery[packet.node_id] = packet.battery_v

        if packet.kind == "HB":
            self._handle_heartbeat(packet)
        elif packet.kind == "VIB":
            self._handle_vibration(packet)
        else:
            self.log(f"[lora] test packet from {packet.node_id}: "
                     f"rssi={packet.rssi} snr={packet.snr}")
            self.store.add(
                kind="system",
                node_id=packet.node_id,
                label="link-test",
                rssi=packet.rssi,
                snr=packet.snr,
                battery_v=packet.battery_v,
            )

    def _handle_heartbeat(self, packet: Packet) -> None:
        self.store.add(
            kind="heartbeat",
            node_id=packet.node_id,
            rssi=packet.rssi,
            snr=packet.snr,
            battery_v=packet.battery_v,
            meta={"uptime_s": packet.uptime_s},
        )
        self.log(
            f"[hb] {packet.node_id} battery={packet.battery_v or '?'} V "
            f"rssi={packet.rssi} snr={packet.snr} uptime={packet.uptime_s}s"
        )
        if (
            packet.battery_v is not None
            and packet.battery_v < float(self.cfg.alerts.low_battery_v)
            and self.low_battery_cooldown.allow(packet.node_id)
        ):
            message = (
                f"LOW BATTERY: node {packet.node_id} at {packet.battery_v:.2f} V. "
                f"Service the solar/battery pack."
            )
            self.alerter.alert("Low battery", message)
            self.store.add(
                kind="system",
                node_id=packet.node_id,
                label="low-battery",
                battery_v=packet.battery_v,
            )

    def _handle_vibration(self, packet: Packet) -> None:
        self.store.add(
            kind="vibration",
            node_id=packet.node_id,
            rssi=packet.rssi,
            snr=packet.snr,
            battery_v=packet.battery_v,
            meta={"count": packet.count, "uptime_s": packet.uptime_s},
        )
        self.log(
            f"[vib] {packet.node_id} pulses={packet.count} "
            f"rssi={packet.rssi} snr={packet.snr}"
        )
        if not self.node_cooldown.allow(f"vib:{packet.node_id}"):
            self.counters["vibration_suppressed"] += 1
            return
        self._pending_triggers.append(packet)

    # ------------------------------------------------------------------ vision
    def _classify(self, frame) -> Prediction | None:
        if self._simulate_vision:
            if self._rng.random() < 0.65:
                return Prediction("logging", self._rng.uniform(0.72, 0.96), {})
            return Prediction("normal", self._rng.uniform(0.70, 0.95), {})
        return self.detector.classify(frame)

    def _run_burst(self, trigger: Packet) -> None:
        frames = max(1, int(self.cfg.vision.burst_frames))
        spacing = float(self.cfg.vision.burst_spacing_s)
        results: list[tuple[Prediction, object]] = []
        best: tuple[float, Prediction, object] | None = None

        self.log(f"[burst] {trigger.node_id}: capturing {frames} frames")
        for index in range(frames):
            frame = self.camera.read()
            if frame is not None:
                prediction = self._classify(frame)
                if prediction is not None:
                    self.counters["burst_frames"] += 1
                    results.append((prediction, frame))
                    if best is None or prediction.score > best[0]:
                        best = (prediction.score, prediction, frame)
            if index < frames - 1:
                time.sleep(spacing)

        if not results:
            self.log("[burst] no frames available, vibration logged only")
            self._maybe_unconfirmed(trigger, None, None)
            return

        self._evaluate_burst(trigger, results, best)

    def _evaluate_burst(self, trigger, results, best) -> None:
        threshold = float(self.cfg.detector.threshold)
        high = float(self.cfg.detector.high_confidence)
        min_votes = max(1, int(self.cfg.detector.min_votes))
        hits: dict[str, list[float]] = defaultdict(list)
        for prediction, _frame in results:
            if (
                prediction.label in self.cfg.detector.alert_classes
                and prediction.score >= threshold
            ):
                hits[prediction.label].append(prediction.score)

        confirmed_label = None
        confirmed_score = 0.0
        for label, scores in hits.items():
            if len(scores) >= min_votes or max(scores) >= high:
                confirmed_label = label
                confirmed_score = max(scores)
                break

        # Also accept a single very confident frame outside alert_classes.
        if confirmed_label is None and best is not None:
            score, prediction, _frame = best
            if prediction.label in self.cfg.detector.alert_classes and score >= high:
                confirmed_label, confirmed_score = prediction.label, score

        _score, best_prediction, best_frame = best
        if confirmed_label:
            self._record_detection(
                label=confirmed_label,
                score=confirmed_score,
                frame=best_frame,
                node_id=trigger.node_id,
                confirmed=True,
                meta={
                    "source": "vibration",
                    "frames": len(results),
                    "hits": {k: len(v) for k, v in hits.items()},
                },
            )
            return

        # No confirmation: keep the best frame and the vibration evidence.
        if best_prediction.score >= threshold:
            self._record_detection(
                label=best_prediction.label,
                score=best_prediction.score,
                frame=best_frame,
                node_id=trigger.node_id,
                confirmed=False,
                meta={
                    "source": "vibration",
                    "frames": len(results),
                    "hits": {k: len(v) for k, v in hits.items()},
                },
            )
        self._maybe_unconfirmed(trigger, best_prediction, best_frame)

    def _maybe_unconfirmed(self, trigger, prediction, frame) -> None:
        if not self.cfg.alerts.alert_unconfirmed:
            return
        if not self.alert_cooldown.allow(f"unconfirmed:{trigger.node_id}"):
            return
        label = prediction.label if prediction else "motion"
        score = prediction.score if prediction else 0.0
        image = self._save_snapshot(frame, label) if frame is not None else None
        message = (
            f"VIBRATION at {trigger.node_id} ({trigger.count} pulses) "
            f"not visually confirmed. best={label} {score:.0%}."
        )
        self.alerter.alert("Unconfirmed vibration", message, image)

    # ----------------------------------------------------------------- alerts
    def _record_detection(
        self,
        label: str,
        score: float,
        frame,
        node_id: str,
        confirmed: bool,
        meta: dict,
    ) -> None:
        image_path = self._save_snapshot(frame, label) if frame is not None else None
        self.store.add(
            kind="detection" if confirmed else "suspect",
            node_id=node_id,
            label=label,
            score=score,
            image_path=str(image_path) if image_path else None,
            battery_v=self._last_battery.get(node_id),
            meta=meta,
        )
        if not confirmed:
            self.log(f"[vision] suspect '{label}' {score:.2f} at {node_id}")
            return

        self.counters["confirmed"] += 1
        self.log(f"[DETECTION] {label} {score:.2f} at {node_id} -> {image_path}")
        if not self.alert_cooldown.allow(f"confirmed:{node_id}"):
            self.counters["alerts_suppressed"] += 1
            return

        battery = self._last_battery.get(node_id)
        battery_text = f"{battery:.2f}V" if battery is not None else "?"
        stamp = datetime.now().strftime("%d-%b %H:%M")
        message = (
            f"TREE ALERT: {label} detected at node {node_id}. "
            f"Confidence {score:.0%}. Battery {battery_text}. {stamp}."
        )
        self.alerter.alert("Tree smuggling detected", message, str(image_path))

    def _save_snapshot(self, frame, label: str) -> Path:
        stamp = datetime.now()
        day_dir = self.snapshot_dir / stamp.strftime("%Y%m%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        safe_label = "".join(c if c.isalnum() else "-" for c in label)[:20]
        name = f"{stamp.strftime('%H%M%S')}_{safe_label}.jpg"
        path = day_dir / name
        cv2.imwrite(str(path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return path

    # ------------------------------------------------------------------ stats
    def _log_stats(self) -> None:
        now = time.monotonic()
        if now - self._last_stats < 60:
            return
        self._last_stats = now
        active = self.store.today_counts()
        self.log(
            "[stats] "
            + " ".join(f"{key}={value}" for key, value in sorted(self.counters.items()))
            + f" | today={active}"
        )


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Forest Guard gateway")
    parser.add_argument("--config", default="config.yaml", help="YAML config path")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="simulate LoRa packets and classifier output (demo)",
    )
    parser.add_argument("--simulate-lora", action="store_true")
    parser.add_argument("--simulate-vision", action="store_true")
    parser.add_argument("--no-dashboard", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.config)
    if args.simulate:
        cfg.simulate.lora = True
        cfg.simulate.vision = True
    if args.simulate_lora:
        cfg.simulate.lora = True
    if args.simulate_vision:
        cfg.simulate.vision = True
    if args.no_dashboard:
        cfg.dashboard.enabled = False

    gateway = Gateway(cfg)

    def _shutdown(_signum, _frame):
        gateway.stop_event = True

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    gateway.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
