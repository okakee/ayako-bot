"""Sliding-window limits so one person or channel cannot run up the API bill."""

import math
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    retry_after: float = 0.0
    scope: str | None = None


class SlidingWindowLimiter:
    def __init__(
        self,
        *,
        user_limit: int,
        user_window: float,
        channel_limit: int,
        channel_window: float,
        clock=None,
    ):
        if user_limit < 1 or channel_limit < 1:
            raise ValueError("limits must be positive")
        if user_window <= 0 or channel_window <= 0:
            raise ValueError("windows must be positive")
        self.user_limit = user_limit
        self.user_window = user_window
        self.channel_limit = channel_limit
        self.channel_window = channel_window
        self._clock = clock or time.monotonic
        self._hits: dict[tuple[str, int], list[float]] = {}

    def check(self, user_id: int, channel_id: int) -> RateDecision:
        now = float(self._clock())
        user_retry = self._retry(("user", user_id), self.user_limit, self.user_window, now)
        if user_retry > 0:
            return RateDecision(False, user_retry, "user")
        channel_retry = self._retry(
            ("channel", channel_id), self.channel_limit, self.channel_window, now
        )
        if channel_retry > 0:
            return RateDecision(False, channel_retry, "channel")
        self._record(("user", user_id), self.user_window, now)
        self._record(("channel", channel_id), self.channel_window, now)
        return RateDecision(True)

    def _prune(self, key: tuple[str, int], window: float, now: float) -> list[float]:
        fresh = [stamp for stamp in self._hits.get(key, []) if now - stamp < window]
        self._hits[key] = fresh
        return fresh

    def _retry(self, key: tuple[str, int], limit: int, window: float, now: float) -> float:
        hits = self._prune(key, window, now)
        if len(hits) < limit:
            return 0.0
        return max(0.0, window - (now - hits[0]))

    def _record(self, key: tuple[str, int], window: float, now: float) -> None:
        hits = self._prune(key, window, now)
        hits.append(now)
        self._hits[key] = hits


def rate_limit_message(decision: RateDecision) -> str:
    seconds = max(1, math.ceil(decision.retry_after))
    if decision.scope == "channel":
        return f"このチャンネルは混み合っています。{seconds}秒ほど待ってからもう一度試してください。"
    return f"リクエストが多すぎます。{seconds}秒ほど待ってからもう一度話しかけてください。"
