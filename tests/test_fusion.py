from src.fusion import confirm_detection

ALERT_CLASSES = ["logging"]


def decide(label="logging", score=0.8, hits=1, flags="", threshold=0.7, high=0.9, min_votes=3):
    return confirm_detection(
        label=label,
        score=score,
        hits=hits,
        sensor_flags=flags,
        threshold=threshold,
        high_confidence=high,
        min_votes=min_votes,
        alert_classes=ALERT_CLASSES,
    )


def test_below_threshold_never_confirms():
    assert decide(score=0.69, hits=9, flags="VS") is False


def test_high_confidence_single_frame_confirms():
    assert decide(score=0.95, hits=1, flags="") is True


def test_non_alert_class_never_confirms():
    assert decide(label="normal", score=0.99, hits=9, flags="VS") is False


def test_multiple_votes_confirm_without_sensors():
    assert decide(score=0.75, hits=3, flags="") is True
    assert decide(score=0.75, hits=2, flags="") is False


def test_sensor_evidence_lowers_the_bar():
    assert decide(score=0.72, hits=1, flags="V") is True
    assert decide(score=0.72, hits=1, flags="S") is True
    assert decide(score=0.72, hits=1, flags="") is False
