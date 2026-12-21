from src.sensors import vibration_window_active


def test_pulse_count_triggers_for_bare_switch():
    assert vibration_window_active(
        pulses=8, active_ratio=0.02, pulse_threshold=8, active_ratio_threshold=0.15
    ) is True


def test_sustained_active_level_triggers_for_module():
    # The SW-420 comparator output can stay active while vibration continues,
    # producing few edges but a high active ratio.
    assert vibration_window_active(
        pulses=1, active_ratio=0.40, pulse_threshold=8, active_ratio_threshold=0.15
    ) is True


def test_quiet_window_does_not_trigger():
    assert vibration_window_active(
        pulses=3, active_ratio=0.04, pulse_threshold=8, active_ratio_threshold=0.15
    ) is False
