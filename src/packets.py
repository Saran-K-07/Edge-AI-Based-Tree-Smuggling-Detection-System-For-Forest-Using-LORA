"""Compact LoRa packet format shared by the Pico nodes and the gateway.

The payload is small JSON (roughly 50-80 bytes) so it fits comfortably in a
single LoRa packet at SF9/125 kHz and stays readable when sniffing the link.

Wire keys are short to save airtime:
    m  magic "TS1"
    t  packet type: VIB | HB | TEST
    i  node id
    s  sequence number
    c  vibration pulse count
    v  battery voltage (volts)
    u  node uptime (seconds)
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

MAGIC = "TS1"
KINDS = frozenset({"VIB", "HB", "TEST"})
MAX_PAYLOAD = 200


@dataclass
class Packet:
    kind: str
    node_id: str
    seq: int = 0
    count: int = 0
    battery_v: float | None = None
    uptime_s: int | None = None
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
            return cls(
                kind=kind,
                node_id=node_id,
                seq=num("s", int, 0, 2**31 - 1) or 0,
                count=num("c", int, 0, 1_000_000) or 0,
                battery_v=num("v", float, 0.0, 30.0),
                uptime_s=num("u", int, 0, 2**31 - 1),
                rssi=rssi,
                snr=snr,
            )
        except (TypeError, ValueError):
            return None


class SeqDeduper:
    """Suppress repeated copies of the same packet.

    Pico nodes transmit each alert two or three times for reliability; the
    gateway keeps a short memory of (node, seq) so repeats count once.
    """

    def __init__(self, window_s: float = 60.0, max_entries: int = 512):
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
