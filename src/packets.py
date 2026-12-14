"""Compact LoRa packet format shared by the Pi node and the Pico base station.

The payload is small JSON (roughly 50-110 bytes) so it fits comfortably in a
single LoRa packet at SF9/125 kHz and stays readable when sniffing the link.

Wire keys are short to save airtime:
    m  magic "TS1"
    t  packet type: ALERT | HB | TEST | ACK | VIB
    i  sender id
    s  sequence number
    c  vibration pulse count (legacy sensor node)
    v  battery voltage (volts)
    u  uptime (seconds)
    l  event label (e.g. logging)
    f  confidence 0..1
    g  sensor flags (V = vibration, S = sound)
    a  acknowledged sequence number
    o  1 = delivered, 0 = failed
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

MAGIC = "TS1"
KINDS = frozenset({"ALERT", "HB", "TEST", "ACK", "VIB"})
MAX_PAYLOAD = 220
MAX_LABEL = 20
MAX_SENSORS = 8


@dataclass
class Packet:
    kind: str
    node_id: str
    seq: int = 0
    count: int = 0
    battery_v: float | None = None
    uptime_s: int | None = None
    label: str | None = None
    score: float | None = None
    sensors: str | None = None
    ack_seq: int | None = None
    ok: bool | None = None
    rssi: float | None = None
    snr: float | None = None
    received_at: float = field(default_factory=time.time)

    def encode(self) -> bytes:
        obj = {"m": MAGIC, "t": self.kind, "i": self.node_id, "s": int(self.seq)}
        if self.count:
            obj["c"] = int(self.count)
        if self.battery_v is not None:
            obj["v"] = round(float(self.battery_v), 2)
        if self.uptime_s is not None:
            obj["u"] = int(self.uptime_s)
        if self.label:
            obj["l"] = str(self.label)[:MAX_LABEL]
        if self.score is not None:
            obj["f"] = round(float(self.score), 3)
        if self.sensors:
            obj["g"] = str(self.sensors)[:MAX_SENSORS]
        if self.ack_seq is not None:
            obj["a"] = int(self.ack_seq)
        if self.ok is not None:
            obj["o"] = 1 if self.ok else 0

        payload = json.dumps(obj, separators=(",", ":")).encode()
        if len(payload) > MAX_PAYLOAD:
            raise ValueError(f"packet too large: {len(payload)} bytes")
        return payload

    @classmethod
    def decode(
        cls,
        raw: bytes | str,
        rssi: float | None = None,
        snr: float | None = None,
    ) -> "Packet | None":
        try:
            if isinstance(raw, (bytes, bytearray)):
                raw = bytes(raw).decode("utf-8", errors="replace").strip("\x00")
            obj = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None

        if not isinstance(obj, dict) or obj.get("m") != MAGIC:
            return None
        kind = obj.get("t")
        node_id = obj.get("i")
        if kind not in KINDS or not isinstance(node_id, str):
            return None
        node_id = node_id.strip()
        if not 0 < len(node_id) <= 16:
            return None

        def num(key, cast, lo, hi):
            value = obj.get(key)
            if value is None:
                return None
            value = cast(value)
            if value < lo or value > hi:
                raise ValueError(f"{key} out of range")
            return value

        try:
            label = obj.get("l")
            if label is not None:
                if not isinstance(label, str):
                    raise ValueError("label must be a string")
                label = label.strip()[:MAX_LABEL] or None
            sensors = obj.get("g")
            if sensors is not None:
                if not isinstance(sensors, str):
                    raise ValueError("sensors must be a string")
                sensors = sensors.strip()[:MAX_SENSORS] or None
            ok_value = obj.get("o")
            if ok_value is not None:
                if ok_value not in (0, 1, True, False):
                    raise ValueError("ok must be 0 or 1")
                ok_value = bool(ok_value)

            return cls(
                kind=kind,
                node_id=node_id,
                seq=num("s", int, 0, 2**31 - 1) or 0,
                count=num("c", int, 0, 1_000_000) or 0,
                battery_v=num("v", float, 0.0, 30.0),
                uptime_s=num("u", int, 0, 2**31 - 1),
                label=label,
                score=num("f", float, 0.0, 1.0),
                sensors=sensors,
                ack_seq=num("a", int, 0, 2**31 - 1),
                ok=ok_value,
                rssi=rssi,
                snr=snr,
            )
        except (TypeError, ValueError):
            return None


class SeqDeduper:
    """Suppress repeated copies of the same packet.

    Nodes transmit each alert until acknowledged. The base keeps a short memory
    of (node, seq) so a retry is re-acknowledged without sending a second SMS.
    """

    def __init__(self, window_s: float = 600.0, max_entries: int = 512):
        self.window_s = window_s
        self.max_entries = max_entries
        self._seen: dict[tuple[str, int], float] = {}

    def is_duplicate(self, packet: Packet, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        self._prune(now)
        key = (packet.node_id, packet.seq)
        if key in self._seen:
            return True
        self._seen[key] = now
        if len(self._seen) > self.max_entries:
            oldest = min(self._seen, key=self._seen.get)
            self._seen.pop(oldest, None)
        return False

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_s
        expired = [k for k, ts in self._seen.items() if ts < cutoff]
        for key in expired:
            self._seen.pop(key, None)
