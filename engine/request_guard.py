"""Bounded sliding-window limiter for operator API requests."""
from __future__ import annotations
import math
import threading
import time
from collections import OrderedDict, deque
from typing import Callable

class RequestRateLimiter:
    """Limit requests per TCP peer without trusting forwarded headers."""
    def __init__(self, limit: int = 120, window_seconds: float = 60.0,
                 max_clients: int = 1024,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if limit < 1 or window_seconds <= 0 or max_clients < 1:
            raise ValueError("rate-limit settings must be positive")
        self.limit = int(limit)
        self.window_seconds = float(window_seconds)
        self.max_clients = int(max_clients)
        self.clock = clock
        self._clients: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, peer: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = self.clock()
        with self._lock:
            events = self._clients.pop(peer, deque())
            cutoff = now - self.window_seconds
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.limit:
                retry_after = max(1, math.ceil(self.window_seconds - (now - events[0])))
                self._clients[peer] = events
                return False, retry_after
            events.append(now)
            self._clients[peer] = events
            while len(self._clients) > self.max_clients:
                self._clients.popitem(last=False)
            return True, 0
