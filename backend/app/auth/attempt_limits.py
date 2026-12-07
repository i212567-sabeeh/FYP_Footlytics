"""Sliding-window attempt limits for the public sign-in and sign-up endpoints."""

import math
import time
from collections import deque
from collections.abc import Callable, Sequence
from threading import Lock

from fastapi import HTTPException, Request

# Enough distinct keys for real use, and a bound on memory. A key is never dropped
# while inside its window, since that would reset its count: when every slot is
# in use, an attempt that needs a new key waits until the oldest key expires.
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
        return self.acquire_all([(key, limit)], window)

    def acquire_all(
        self, limits: Sequence[tuple[str, int]], window: float
    ) -> int | None:
        """Like acquire, for several keys at once: count all of them or none."""
        with self._lock:
            now = self.clock()
            counts = {key: self._recent(key, window, now) for key, _ in limits}
            waits = [
                counts[key][-limit] + window - now
                for key, limit in limits
                if len(counts[key]) >= limit
            ]
            new_keys = sum(key not in self._attempts for key in counts)
            if not waits and len(self._attempts) + new_keys > MAX_KEYS:
                self._sweep(window, now)
                if len(self._attempts) + new_keys > MAX_KEYS:
                    oldest = min(
                        (attempts[-1] for attempts in self._attempts.values()),
                        default=now,
                    )
                    waits.append(oldest + window - now)
            if waits:
                return max(1, math.ceil(max(waits)))
            for key, attempts in counts.items():
                attempts.append(now)
                self._attempts[key] = attempts
            return None

    def release(self, key: str) -> None:
        """Take back the latest attempt counted for key, after it succeeded."""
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
        attempts = self._attempts.get(key, deque())
        while attempts and attempts[0] <= now - window:
            attempts.popleft()
        if not attempts:
            self._attempts.pop(key, None)
        return attempts

    def _sweep(self, window: float, now: float) -> None:
        expired = [k for k, v in self._attempts.items() if v[-1] <= now - window]
        for key in expired:
            del self._attempts[key]


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def too_many_attempts(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=429, detail=detail, headers={"Retry-After": str(retry_after)}
    )
