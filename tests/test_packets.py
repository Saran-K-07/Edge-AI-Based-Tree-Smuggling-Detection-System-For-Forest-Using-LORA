from src.packets import Packet, SeqDeduper


def test_roundtrip_vibration_packet():
    original = Packet(
        kind="VIB", node_id="N1", seq=7, count=12, battery_v=12.43, uptime_s=3600
    )
    decoded = Packet.decode(original.encode())
    assert decoded is not None
    assert decoded.kind == "VIB"
    assert decoded.node_id == "N1"
    assert decoded.seq == 7
    assert decoded.count == 12
    assert decoded.battery_v == 12.43
    assert decoded.uptime_s == 3600


def test_roundtrip_heartbeat_without_count():
    packet = Packet(kind="HB", node_id="N2", seq=1, battery_v=3.9)
    decoded = Packet.decode(packet.encode())
    assert decoded is not None
    assert decoded.kind == "HB"
    assert decoded.count == 0
    assert decoded.battery_v == 3.9


def test_rejects_malformed_payloads():
    assert Packet.decode(b"not json") is None
    assert Packet.decode(b'{"m":"XX","t":"VIB","i":"N1"}') is None
    assert Packet.decode(b'{"m":"TS1","t":"BAD","i":"N1"}') is None
    assert Packet.decode(b'{"m":"TS1","t":"VIB"}') is None
    assert Packet.decode(b'{"m":"TS1","t":"VIB","i":""}') is None
    assert Packet.decode(b'{"m":"TS1","t":"VIB","i":"N1","v":999}') is None


def test_duplicate_suppression_and_expiry():
    dedup = SeqDeduper(window_s=60)
    first = Packet(kind="VIB", node_id="N1", seq=1)
    assert dedup.is_duplicate(first, now=0.0) is False
    assert dedup.is_duplicate(first, now=1.0) is True
    assert dedup.is_duplicate(Packet(kind="VIB", node_id="N1", seq=2), now=2.0) is False
    # Same sequence number is accepted again once the window has passed.
    assert dedup.is_duplicate(first, now=120.0) is False
    # Different nodes do not share de-duplication state.
    assert dedup.is_duplicate(Packet(kind="VIB", node_id="N9", seq=1), now=3.0) is False


def test_alert_packet_roundtrip():
    original = Packet(
        kind="ALERT",
        node_id="N1",
        seq=9,
        label="logging",
        score=0.873,
        sensors="VS",
        uptime_s=120,
    )
    decoded = Packet.decode(original.encode())
    assert decoded is not None
    assert decoded.kind == "ALERT"
    assert decoded.label == "logging"
    assert abs(decoded.score - 0.873) < 1e-9
    assert decoded.sensors == "VS"
    assert decoded.ok is None


def test_ack_packet_roundtrip():
    ack = Packet(kind="ACK", node_id="B1", ack_seq=9, ok=True)
    decoded = Packet.decode(ack.encode())
    assert decoded is not None
    assert decoded.kind == "ACK"
    assert decoded.ack_seq == 9
    assert decoded.ok is True

    failed = Packet.decode(Packet(kind="ACK", node_id="B1", ack_seq=3, ok=False).encode())
    assert failed is not None
    assert failed.ok is False


def test_rejects_invalid_ack_flag():
    assert Packet.decode(b'{"m":"TS1","t":"ACK","i":"B1","a":1,"o":2}') is None
