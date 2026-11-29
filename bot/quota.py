"""Per-user daily cap for paid image generation."""

import threading


class DailyCap:
    def __init__(self, limit: int):
        self.limit = limit
        self._lock = threading.Lock()
        self._counts: dict[tuple[int, str], int] = {}

    def reserve(self, user_id: int, day: str) -> bool:
        with self._lock:
            key = (user_id, day)
            count = self._counts.get(key, 0)
            if count >= self.limit:
                return False
            self._counts[key] = count + 1
            return True

    def release(self, user_id: int, day: str) -> None:
        with self._lock:
            key = (user_id, day)
            count = self._counts.get(key, 0)
            if count > 0:
                self._counts[key] = count - 1
