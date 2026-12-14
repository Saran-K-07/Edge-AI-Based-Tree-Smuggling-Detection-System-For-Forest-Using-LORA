"""Pi edge node: sensors -> camera -> TFLite -> LoRa alert -> Pico base -> SMS.

Flow
----
1. The SW-18010P vibration switch and the KY-037 sound sensor produce events.
2. Events are fused for a short window, then the camera captures a burst.
3. Frames are classified; sensor evidence lowers the confirmation bar.
4. A confirmed detection is stored with a snapshot and sent as an ALERT packet
   over LoRa. The Pico base acknowledges it and sends the SMS.
5. Unacknowledged alerts are retried until the retry budget is exhausted.

Run with:  python -m src.node --config config.yaml
Demo mode: python -m src.node --simulate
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
from .fusion import confirm_detection
from .link import AckTracker
from .lora_link import LoraLink
from .packets import Packet, SeqDeduper
from .sensors import SensorHub


class Node:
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
        self.sensors = SensorHub(
            cfg, simulate=bool(cfg.simulate.sensors), logger=logger
        )

        self.dedup = SeqDeduper(window_s=600)
        self.votes = VoteBuffer(
            window_s=float(cfg.detector.vote_window_s),
            min_votes=int(cfg.detector.min_votes),
        )
        self.alert_cooldown = Cooldown(float(cfg.alerts.cooldown_s))
        self.ack = AckTracker(
            retries=int(cfg.link.retries),
            timeout_s=float(cfg.link.ack_timeout_s),
        )

        self._pending_flags: set[str] = set()
        self._pending_at: float | None = None
        self._next_trigger = 0.0
        self._last_periodic = 0.0
        self._last_stats = time.monotonic()
        self._last_heartbeat = time.monotonic()
        self._started = time.monotonic()
        self._seq = 0
        self._rng = random.Random(7)
        self._simulate_vision = bool(cfg.simulate.vision)
        self.counters: dict[str, int] = defaultdict(int)

    # --------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.log("=" * 64)
        self.log(" Forest Guard - Pi edge node (camera + vibration + sound)")
        self.log(f" node id: {self.cfg.node.node_id}")
        self.log(f" camera : index {self.cfg.camera.index} @ "
                 f"{self.cfg.camera.width}x{self.cfg.camera.height}")
        self.log(f" model  : {'loaded' if self.detector.available else 'motion-only'}")
        self.log(f" lora   : {'SIMULATED' if self.lora.simulate else 'SX1278'} "
                 f"@ {self.cfg.lora.frequency_mhz} MHz -> Pico base")
        self.log(f" sensors: vibration {self.cfg.sensors.vibration.pin}, "
                 f"sound {self.cfg.sensors.sound.pin}")
        self.log("=" * 64)
        self.lora.start()
        self.camera.start()
        self.sensors.start()
        if self.cfg.dashboard.enabled:
            start_dashboard(self.cfg, self.store)
            self.log(f"[dashboard] http://<pi-ip>:{self.cfg.dashboard.port}/")

    def stop(self) -> None:
        self.stop_event = True
        self.sensors.stop()
        self.lora.stop()
        self.camera.stop()
        self.alerter.close()

    # -------------------------------------------------------------------- loop
    def run(self) -> None:
        self.start()
        try:
            while not self.stop_event:
                self._drain_lora()
                self._drain_sensors()
                self._process_pending_trigger()
                self._periodic_vision()
                self._retry_alerts()
                self._heartbeat()
                self._log_stats()
                time.sleep(0.02)
        except KeyboardInterrupt:
            self.log("\n[node] stopping")
        finally:
            self.stop()

    def _drain_lora(self) -> None:
        while True:
            packet = self.lora.get(timeout=0.02)
            if packet is None:
                break
            if packet.kind == "ACK":
                self._handle_ack(packet)
                continue
            if self.dedup.is_duplicate(packet):
                self.counters["duplicates"] += 1
                continue
            self.counters["packets_in"] += 1
            self.log(
                f"[lora] RX {packet.kind} from {packet.node_id} "
                f"rssi={packet.rssi} snr={packet.snr}"
            )

    def _handle_ack(self, packet: Packet) -> None:
        entry = self.ack.acknowledge(packet.ack_seq)
        if entry is None:
            self.counters["ack_unknown"] += 1
            return
        self.counters["ack_ok" if packet.ok else "ack_failed"] += 1
        delivery = "confirmed" if packet.ok else "sms-failed"
        if entry.event_id:
            self.store.update_meta(
                entry.event_id, {"delivery": delivery, "ack_ok": bool(packet.ok)}
            )
        self.log(
            f"[ack] seq={packet.ack_seq} from {packet.node_id} "
            f"delivery={delivery}"
        )

    # ---------------------------------------------------------------- sensors
    def _drain_sensors(self) -> None:
        while True:
            event = self.sensors.get(timeout=0.01)
            if event is None:
                break
            self.counters[f"sensor_{event.kind}"] += 1
            self.store.add(
                kind="sensor",
                node_id=self.cfg.node.node_id,
                label=event.kind,
                score=float(event.value),
                meta={"value": event.value},
            )
            self.log(f"[sensor] {event.kind} value={event.value:.2f}")

            now = time.monotonic()
            if now < self._next_trigger:
                self.counters["sensor_suppressed"] += 1
                continue
            self._pending_flags.add(event.flag)
            if self._pending_at is None:
                self._pending_at = now + float(self.cfg.sensors.fusion_delay_s)

    def _process_pending_trigger(self) -> None:
        if self._pending_at is None:
            return
        now = time.monotonic()
        if now < self._pending_at:
            return
        flags = "".join(sorted(self._pending_flags))
        self._pending_flags.clear()
        self._pending_at = None
        self.counters["trigger_bursts"] += 1
        self._run_burst(flags)
        self._next_trigger = time.monotonic() + float(
            self.cfg.sensors.trigger_cooldown_s
        )

    # ------------------------------------------------------------------ vision
    def _classify(self, frame) -> Prediction | None:
        if self._simulate_vision:
            if self._rng.random() < 0.7:
                return Prediction("logging", self._rng.uniform(0.74, 0.96), {})
            return Prediction("normal", self._rng.uniform(0.70, 0.95), {})
        return self.detector.classify(frame)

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
                confirmed=True,
                flags="",
                source="periodic",
                hits=votes,
            )

    def _run_burst(self, flags: str) -> None:
        frames = max(1, int(self.cfg.vision.burst_frames))
        spacing = float(self.cfg.vision.burst_spacing_s)
        results: list[tuple[Prediction, object]] = []
        best: tuple[Prediction, object] | None = None

        self.log(f"[burst] sensors={flags or '-'}: capturing {frames} frames")
        for index in range(frames):
            frame = self.camera.read()
            if frame is not None:
                prediction = self._classify(frame)
                if prediction is not None:
                    self.counters["burst_frames"] += 1
                    results.append((prediction, frame))
                    if best is None or prediction.score > best[0].score:
                        best = (prediction, frame)
            if index < frames - 1:
                time.sleep(spacing)

        if not results:
            self.log("[burst] no frames available")
            return

        alert_label = None
        alert_score = 0.0
        hits = 0
        for prediction, _frame in results:
            if (
                prediction.label in self.cfg.detector.alert_classes
                and prediction.score >= float(self.cfg.detector.threshold)
                and prediction.score > alert_score
            ):
                alert_label = prediction.label
                alert_score = prediction.score
        if alert_label is not None:
            hits = sum(
                1
                for prediction, _frame in results
                if prediction.label == alert_label
                and prediction.score >= float(self.cfg.detector.threshold)
            )

        confirmed = alert_label is not None and confirm_detection(
            label=alert_label,
            score=alert_score,
            hits=hits,
            sensor_flags=flags,
            threshold=float(self.cfg.detector.threshold),
            high_confidence=float(self.cfg.detector.high_confidence),
            min_votes=int(self.cfg.detector.min_votes),
            alert_classes=self.cfg.detector.alert_classes,
        )

        best_prediction, best_frame = best
        if confirmed:
            self._record_detection(
                label=alert_label,
                score=alert_score,
                frame=best_frame,
                confirmed=True,
                flags=flags,
                source="sensors",
                hits=hits,
            )
            return

        if best_prediction.score >= float(self.cfg.detector.threshold):
            self._record_detection(
                label=best_prediction.label,
                score=best_prediction.score,
                frame=best_frame,
                confirmed=False,
                flags=flags,
                source="sensors",
                hits=hits,
            )
        else:
            self.log(
                f"[burst] no confident detection (best {best_prediction.label} "
                f"{best_prediction.score:.2f})"
            )

    # ------------------------------------------------------------------ alert
    def _record_detection(
        self,
        label: str,
        score: float,
        frame,
        confirmed: bool,
        flags: str,
        source: str,
        hits: int,
    ) -> None:
        image_path = self._save_snapshot(frame, label) if frame is not None else None
        event_id = self.store.add(
            kind="detection" if confirmed else "suspect",
            node_id=self.cfg.node.node_id,
            label=label,
            score=score,
            image_path=str(image_path) if image_path else None,
            meta={
                "source": source,
                "sensors": flags,
                "hits": hits,
                "delivery": "pending" if confirmed else "n/a",
            },
        )
        if not confirmed:
            self.log(f"[vision] suspect '{label}' {score:.2f} sensors={flags or '-'}")
            if not self.cfg.alerts.alert_unconfirmed:
                return
            if not self.alert_cooldown.allow(f"unconfirmed:{self.cfg.node.node_id}"):
                self.store.update_meta(event_id, {"delivery": "suppressed"})
                return
            self._dispatch_alert(label, score, flags, event_id, image_path, "unconfirmed")
            return

        self.counters["confirmed"] += 1
        self.log(f"[DETECTION] {label} {score:.2f} sensors={flags or '-'} -> {image_path}")
        if not self.alert_cooldown.allow(f"confirmed:{self.cfg.node.node_id}"):
            self.counters["alerts_suppressed"] += 1
            self.store.update_meta(event_id, {"delivery": "suppressed"})
            return
        self._dispatch_alert(label, score, flags, event_id, image_path, "confirmed")

    def _dispatch_alert(
        self,
        label: str,
        score: float,
        flags: str,
        event_id: int,
        image_path: Path | None,
        status: str,
    ) -> None:
        packet = self._new_packet(
            kind="ALERT",
            label=label,
            score=score,
            sensors=flags or None,
            uptime_s=int(time.monotonic() - self._started),
        )
        self.ack.add(packet, event_id=event_id)
        queued = self.lora.send(packet)
        if not queued:
            self.store.update_meta(event_id, {"delivery": "queue-full"})
        sensors = "+".join(flags) if flags else "vision"
        prefix = "UNCONFIRMED " if status == "unconfirmed" else ""
        stamp = datetime.now().strftime("%d-%b %H:%M")
        message = (
            f"{prefix}TREE ALERT: {label} at node {self.cfg.node.node_id}. "
            f"Confidence {score:.0%}. Sensors {sensors}. {stamp}."
        )
        self.alerter.alert(
            "Unconfirmed activity" if status == "unconfirmed" else "Tree smuggling detected",
            message,
            str(image_path) if image_path else None,
        )

    def _retry_alerts(self) -> None:
        due, dropped = self.ack.poll()
        for entry in due:
            self.lora.send(entry.packet)
            self.log(
                f"[retry] ALERT seq={entry.packet.seq} "
                f"attempt {entry.attempts}/{self.cfg.link.retries}"
            )
        for entry in dropped:
            if entry.event_id:
                self.store.update_meta(entry.event_id, {"delivery": "timeout"})
            self.log(f"[retry] ALERT seq={entry.packet.seq} unacknowledged, giving up")

    def _heartbeat(self) -> None:
        now = time.monotonic()
        interval = float(self.cfg.link.heartbeat_interval_s)
        if now - self._last_heartbeat < interval:
            return
        self._last_heartbeat = now
        packet = self._new_packet(
            kind="HB", uptime_s=int(now - self._started)
        )
        self.lora.send(packet)

    # ----------------------------------------------------------------- helpers
    def _new_packet(self, kind: str, **kwargs) -> Packet:
        self._seq = (self._seq + 1) % 2_000_000_000
        return Packet(
            kind=kind, node_id=self.cfg.node.node_id, seq=self._seq, **kwargs
        )

    def _save_snapshot(self, frame, label: str) -> Path:
        stamp = datetime.now()
        day_dir = self.snapshot_dir / stamp.strftime("%Y%m%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        safe_label = "".join(c if c.isalnum() else "-" for c in label)[:20]
        name = f"{stamp.strftime('%H%M%S')}_{safe_label}.jpg"
        path = day_dir / name
        cv2.imwrite(str(path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return path

    def _log_stats(self) -> None:
        now = time.monotonic()
        if now - self._last_stats < 60:
            return
        self._last_stats = now
        active = self.store.today_counts()
        self.log(
            "[stats] "
            + " ".join(f"{key}={value}" for key, value in sorted(self.counters.items()))
            + f" | pending_alerts={len(self.ack)}"
            + f" | today={active}"
        )


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Forest Guard Pi edge node")
    parser.add_argument("--config", default="config.yaml", help="YAML config path")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="simulate sensors, LoRa ACKs and classifier output (demo)",
    )
    parser.add_argument("--simulate-lora", action="store_true")
    parser.add_argument("--simulate-vision", action="store_true")
    parser.add_argument("--simulate-sensors", action="store_true")
    parser.add_argument("--no-dashboard", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.config)
    if args.simulate:
        cfg.simulate.lora = True
        cfg.simulate.vision = True
        cfg.simulate.sensors = True
    if args.simulate_lora:
        cfg.simulate.lora = True
    if args.simulate_vision:
        cfg.simulate.vision = True
    if args.simulate_sensors:
        cfg.simulate.sensors = True
    if args.no_dashboard:
        cfg.dashboard.enabled = False

    node = Node(cfg)

    def _shutdown(_signum, _frame):
        node.stop_event = True

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    node.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
