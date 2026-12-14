"""Alert retry/acknowledgement tracking for the LoRa uplink.

The Pi node keeps sending an ALERT until the Pico base acknowledges it. This
module holds the pending state and is transport-agnostic so it can be tested
without radios.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .packets import Packet


@dataclass
class PendingAlert:
    packet: Packet
    event_id: int | None
    attempts: int
    next_at: float
    added_at: float


class AckTracker:
    def __init__(
        self,
        retries: int = 4,
        timeout_s: float = 8.0,
        max_age_s: float = 600.0,
    ):
        self.retries = max(1, int(retries))
        self.timeout_s = float(timeout_s)
        self.max_age_s = float(max_age_s)
        self._pending: dict[int, PendingAlert] = {}

    def add(
        self,
        packet: Packet,
        event_id: int | None = None,
        now: float | None = None,
    ) -> PendingAlert:
        now = time.monotonic() if now is None else now
        entry = PendingAlert(
            packet=packet,
            event_id=event_id,
            attempts=1,
            next_at=now + self.timeout_s,
            added_at=now,
        )
        self._pending[packet.seq] = entry
        return entry

    def poll(
        self, now: float | None = None
    ) -> tuple[list[PendingAlert], list[PendingAlert]]:
        """Return (retries_due, dropped) without mutating packets."""
        now = time.monotonic() if now is None else now
        due: list[PendingAlert] = []
        dropped: list[PendingAlert] = []
        for seq, entry in list(self._pending.items()):
            if now - entry.added_at > self.max_age_s:
                dropped.append(self._pending.pop(seq))
                continue
            if now < entry.next_at:
                continue
            if entry.attempts >= self.retries:
                dropped.append(self._pending.pop(seq))
                continue
            entry.attempts += 1
            entry.next_at = now + self.timeout_s
            due.append(entry)
        return due, dropped

    def acknowledge(self, seq: int | None) -> PendingAlert | None:
        if seq is None:
            return None
        return self._pending.pop(seq, None)

    def pending(self) -> list[PendingAlert]:
        return list(self._pending.values())

    def __len__(self) -> int:
        return len(self._pending)
