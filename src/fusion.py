"""Fusion rule for sensor-triggered vision detections.

Kept as a pure function so the decision is easy to test and tune.
"""
from __future__ import annotations


def confirm_detection(
    label: str,
    score: float,
    hits: int,
    sensor_flags: str,
    threshold: float,
    high_confidence: float,
    min_votes: int,
    alert_classes: list[str] | tuple[str, ...],
) -> bool:
    """Return True when the evidence is strong enough to alert.

    - A frame below the per-frame threshold never confirms.
    - One very confident frame confirms alone.
    - Otherwise multiple matching frames confirm.
    - A vibration/sound trigger lowers the bar to a single matching frame.
    """
    if label not in alert_classes or score < threshold:
        return False
    if score >= high_confidence:
        return True
    if hits >= max(1, int(min_votes)):
        return True
    if sensor_flags and hits >= 1:
        return True
    return False
