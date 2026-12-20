"""
Simple in-memory limits that protect the OpenAI bill of a publicly deployed analyzer.

Every analysis is a paid model call, and the deployed URL is public. These limits
make it harder for anyone who finds the URL to run up costs:

- MAX_CODE_CHARS:          largest code submission accepted (default 20,000 characters)
- RATE_LIMIT_PER_HOUR:     analyses per visitor (IP address) per hour (default 10)
- DAILY_ANALYSIS_LIMIT:    analyses per UTC day across all visitors (default 200)
- MAX_CONCURRENT_ANALYSES: analyses running at the same time (default 2)

Set any of them to 0 to turn that limit off (not recommended for public deployments).

The counters live in memory, so they are per container and reset when the container
restarts or scales to zero. That is fine for this course (both clouds run at most one
instance), but they are a first line of defence, not a guarantee: always set a
spending limit on your OpenAI account as the real backstop.
"""

import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Callable, Deque, Dict, Optional


def env_int(name: str, default: int) -> int:
    """Read a whole number from the environment, falling back to the default."""
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


class RateLimiter:
    """Sliding-window limit of max_requests per window_seconds for each key (visitor)."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.clock = clock
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> Deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            return deque()
        while hits and now - hits[0] >= self.window_seconds:
            hits.popleft()
        if not hits:
            del self._hits[key]
        return hits

    def check(self, key: str) -> bool:
        """True if key may make another request now (does not count it)."""
        if self.max_requests <= 0:
            return True
        with self._lock:
            return len(self._prune(key, self.clock())) < self.max_requests

    def record(self, key: str) -> None:
        """Count one request for key."""
        if self.max_requests <= 0:
            return
        with self._lock:
            now = self.clock()
            self._prune(key, now)
            self._hits.setdefault(key, deque()).append(now)
            # Keep memory bounded: occasionally drop visitors whose window has expired
            if len(self._hits) > 10_000:
                for k in list(self._hits):
                    self._prune(k, now)

    def allow(self, key: str) -> bool:
        """Check and, if allowed, count one request."""
        if not self.check(key):
            return False
        self.record(key)
        return True


def _utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class DailyLimit:
    """Limit of max_per_day requests in total, resetting at midnight UTC."""

    def __init__(self, max_per_day: int, today: Callable[[], str] = _utc_today):
        self.max_per_day = max_per_day
        self.today = today
        self._day = ""
        self._count = 0
        self._lock = threading.Lock()

    def _roll(self) -> None:
        day = self.today()
        if day != self._day:
            self._day = day
            self._count = 0

    def check(self) -> bool:
        if self.max_per_day <= 0:
            return True
        with self._lock:
            self._roll()
            return self._count < self.max_per_day

    def record(self) -> None:
        if self.max_per_day <= 0:
            return
        with self._lock:
            self._roll()
            self._count += 1

    def allow(self) -> bool:
        if not self.check():
            return False
        self.record()
        return True


def client_ip_from_headers(forwarded_for: Optional[str], socket_host: Optional[str]) -> str:
    """Best guess at the visitor's IP address.

    Cloud Run and Azure Container Apps sit behind a proxy that appends the real client
    IP to X-Forwarded-For. Entries before it can be set by the client, so use the last one.
    Running locally there is no proxy, so use the socket address.
    """
    if forwarded_for:
        last = forwarded_for.split(",")[-1].strip()
        if last:
            return last
    return socket_host or "unknown"
