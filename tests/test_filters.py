from src.filters import Cooldown, VoteBuffer


def test_vote_buffer_confirms_after_min_votes():
    votes = VoteBuffer(window_s=30, min_votes=3)
    assert votes.consume("logging", now=0.0) is False
    votes.add("logging", now=0.0)
    votes.add("logging", now=1.0)
    assert votes.consume("logging", now=2.0) is False
    votes.add("logging", now=2.0)
    assert votes.consume("logging", now=3.0) is True
    # Consuming a confirmation resets the label.
    assert votes.count("logging", now=3.0) == 0


def test_vote_buffer_expires_old_votes():
    votes = VoteBuffer(window_s=10, min_votes=2)
    votes.add("logging", now=0.0)
    votes.add("logging", now=1.0)
    assert votes.consume("logging", now=100.0) is False


def test_labels_are_independent():
    votes = VoteBuffer(window_s=30, min_votes=2)
    votes.add("logging", now=0.0)
    assert votes.consume("person", now=1.0) is False


def test_cooldown_rate_limits_per_key():
    cooldown = Cooldown(seconds=10)
    assert cooldown.allow("node-a", now=0.0) is True
    assert cooldown.allow("node-a", now=5.0) is False
    assert cooldown.allow("node-b", now=5.0) is True
    assert cooldown.allow("node-a", now=10.0) is True
