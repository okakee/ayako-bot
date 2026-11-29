from bot.ratelimit import SlidingWindowLimiter, rate_limit_message


def test_user_limit_blocks_and_then_expires():
    now = {"t": 0.0}
    limiter = SlidingWindowLimiter(
        user_limit=2,
        user_window=10,
        channel_limit=10,
        channel_window=10,
        clock=lambda: now["t"],
    )
    assert limiter.check(1, 100).allowed
    assert limiter.check(1, 100).allowed
    blocked = limiter.check(1, 100)
    assert not blocked.allowed
    assert blocked.scope == "user"
    assert "リクエストが多すぎます" in rate_limit_message(blocked)
    now["t"] = 10.0
    assert limiter.check(1, 100).allowed


def test_channel_limit_is_shared_by_users():
    limiter = SlidingWindowLimiter(
        user_limit=10,
        user_window=60,
        channel_limit=2,
        channel_window=60,
        clock=lambda: 0.0,
    )
    assert limiter.check(1, 5).allowed
    assert limiter.check(2, 5).allowed
    blocked = limiter.check(3, 5)
    assert not blocked.allowed
    assert blocked.scope == "channel"
    assert "チャンネル" in rate_limit_message(blocked)
    assert limiter.check(3, 6).allowed


def test_retry_after_shrinks_as_time_passes():
    now = {"t": 0.0}
    limiter = SlidingWindowLimiter(
        user_limit=1,
        user_window=30,
        channel_limit=10,
        channel_window=30,
        clock=lambda: now["t"],
    )
    assert limiter.check(7, 1).allowed
    now["t"] = 10
    blocked = limiter.check(7, 1)
    assert blocked.retry_after == 20
