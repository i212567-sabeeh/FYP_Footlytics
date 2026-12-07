"""Sliding-window attempt limits for the public sign-in and sign-up endpoints."""

import math
import time
from collections import deque
from collections.abc import Callable
from threading import Lock

from fastapi import HTTPException, Request

# Enough distinct keys for real use, and a bound on memory. A full limiter drops
# its least recently used key to make room and never refuses an attempt for lack
# of room, so a flood of new clients cannot lock others out. A dropped key starts
# again from zero; sign-in counts each address in a limiter of its own, so one
# address cannot create enough keys to cause drops (see app.api.auth).
MAX_KEYS = 10_000


class AttemptLimiter:
    """Count attempts per key within a window, in this API process only.

    The API runs as one process here; several processes would each keep their
    own counts. Keys use the client address uvicorn reports: the connecting
    address, or the forwarded one when the local proxy connects (see README).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._attempts: dict[str, deque[float]] = {}
        self._lock = Lock()

    def acquire(self, key: str, limit: int, window: float) -> int | None:
        """Check and count one attempt in a single step.

        At the limit, return the whole seconds to wait and count nothing; otherwise
        count the attempt and return None. Counting before a slow check (such as
        password hashing) stops parallel requests from all passing it at once.
        """
        with self._lock:
            now = self.clock()
            attempts = self._recent(key, window, now)
            if len(attempts) >= limit:
                return max(1, math.ceil(attempts[-limit] + window - now))
            attempts.append(now)
            self._attempts[key] = attempts
            while len(self._attempts) > MAX_KEYS:
                del self._attempts[next(iter(self._attempts))]  # Least recently used.
            return None

    def release(self, key: str) -> None:
        """Take back the latest attempt counted for key, when it should not count."""
        with self._lock:
            attempts = self._attempts.get(key)
            if attempts:
                attempts.pop()
                if not attempts:
                    del self._attempts[key]

    def clear(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)

    def _recent(self, key: str, window: float, now: float) -> deque[float]:
        attempts = self._attempts.pop(key, deque())
        while attempts and attempts[0] <= now - window:
            attempts.popleft()
        if attempts:
            self._attempts[key] = attempts  # Reinserted last: most recently used.
        return attempts


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def too_many_attempts(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=429, detail=detail, headers={"Retry-After": str(retry_after)}
    )
