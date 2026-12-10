# SPDX-License-Identifier: GPL-3.0-or-later
"""Hourly limits, so that a script stuck in a loop cannot flood anyone.

Counters live in memory: they start again from zero when the service restarts.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable

WINDOW = 3600.0


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._events: dict[tuple[str, str], deque[float]] = {}

    def take(self, client: str, kind: str, limit: int) -> int | None:
        """Count one more `kind` of action for `client`.

        Returns None when the action is allowed, otherwise the number of
        seconds to wait before the next one will be.
        """
        now = self._clock()
        with self._lock:
            events = self._events.setdefault((client, kind), deque())
            while events and now - events[0] >= WINDOW:
                events.popleft()
            if len(events) < limit:
                events.append(now)
                return None
            if not events:
                # A limit of zero: never allowed.
                return int(WINDOW)
            return max(1, math.ceil(events[0] + WINDOW - now))
