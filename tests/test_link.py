from src.link import AckTracker
from src.packets import Packet


def make_packet(seq: int) -> Packet:
    return Packet(kind="ALERT", node_id="N1", seq=seq, label="logging", score=0.9)


def test_ack_removes_pending_entry():
    tracker = AckTracker(retries=4, timeout_s=8)
    tracker.add(make_packet(1), event_id=10, now=0.0)
    assert len(tracker) == 1
    entry = tracker.acknowledge(1)
    assert entry is not None
    assert entry.event_id == 10
    assert len(tracker) == 0


def test_retry_scheduled_after_timeout():
    tracker = AckTracker(retries=3, timeout_s=8)
    tracker.add(make_packet(1), now=0.0)
    due, dropped = tracker.poll(now=7.9)
    assert due == [] and dropped == []
    due, dropped = tracker.poll(now=8.0)
    assert len(due) == 1 and dropped == []
    assert due[0].attempts == 2


def test_gives_up_after_retry_budget():
    tracker = AckTracker(retries=2, timeout_s=8)
    tracker.add(make_packet(1), now=0.0)
    due, dropped = tracker.poll(now=8.0)
    assert len(due) == 1 and dropped == []
    due, dropped = tracker.poll(now=16.0)
    assert due == []
    assert len(dropped) == 1
    assert len(tracker) == 0


def test_unknown_or_stale_ack_is_ignored():
    tracker = AckTracker()
    assert tracker.acknowledge(99) is None
    assert tracker.acknowledge(None) is None


def test_max_age_drops_entry():
    tracker = AckTracker(retries=10, timeout_s=8, max_age_s=60)
    tracker.add(make_packet(1), now=0.0)
    due, dropped = tracker.poll(now=61.0)
    assert due == []
    assert len(dropped) == 1
