"""Small time-based filters used by the edge node state machine."""
from __future__ import annotations

import time
from collections import defaultdict, deque


class VoteBuffer:
    """Require several detections of the same class inside a time window.

    A single frame from a moving camera is easy to fool. Counting votes across
    frames or periodic checks cuts down on false positives while still reacting
    within the configured window.
    """

    def __init__(self, window_s: float = 30.0, min_votes: int = 3):
        self.window_s = window_s
        self.min_votes = min_votes
        self._votes: dict[str, deque[float]] = defaultdict(deque)

    def add(self, label: str, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        self._prune(now)
        self._votes[label].append(now)
        return len(self._votes[label])

    def count(self, label: str, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        self._prune(now)
        return len(self._votes[label])

    def consume(self, label: str, now: float | None = None) -> bool:
        """Return True once the label has enough votes, then reset it."""
        if self.count(label, now) >= self.min_votes:
            self._votes[label].clear()
            return True
        return False

    def clear(self) -> None:
        self._votes.clear()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_s
        for queue in self._votes.values():
            while queue and queue[0] < cutoff:
                queue.popleft()


class Cooldown:
    """Per-key rate limiter so one node cannot flood the alert channel."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self._last: dict[str, float] = {}

    def allow(
        self,
        key: str,
        seconds: float | None = None,
        now: float | None = None,
    ) -> bool:
        now = time.monotonic() if now is None else now
        limit = self.seconds if seconds is None else seconds
        last = self._last.get(key)
        if last is not None and now - last < limit:
            return False
        self._last[key] = now
        return True
