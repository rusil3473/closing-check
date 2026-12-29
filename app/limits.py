"""In-memory sliding-window rate limits and concurrent live-call tracking."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable


class Limits:
    """Thread-safe in-memory rate limiter and live call counter for one process."""

    def __init__(self, max_live: int = 3, clock: Callable[[], float] = time.monotonic) -> None:
        self._max_live = max_live
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        self._live: set[str] = set()

    def allow(self, key: str, limit: int, window_s: float) -> bool:
        """Allow at most `limit` events per `key` in a sliding `window_s` window.

        Records a timestamp only when the call is allowed.
        """
        if limit <= 0:
            return False
        now = self._clock()
        cutoff = now - window_s
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    def enter(self, call_sid: str) -> bool:
        """Reserve a live call slot. Returns False when max_live calls are already active."""
        with self._lock:
            if call_sid in self._live:
                return True
            if len(self._live) >= self._max_live:
                return False
            self._live.add(call_sid)
            return True

    def leave(self, call_sid: str) -> None:
        """Release a live call slot if held."""
        with self._lock:
            self._live.discard(call_sid)
