"""Sliding-window attempt limits for the public sign-in and sign-up endpoints."""

import math
import time
from collections import deque
from collections.abc import Callable
from threading import Lock

from fastapi import HTTPException, Request

# Enough distinct keys for real use; past this, expired keys are swept and then
# the least recently used half is dropped, so key spraying cannot exhaust memory.
MAX_KEYS = 10_000


class AttemptLimiter:
    """Count attempts per key within a window, in this API process only.

    The API runs as one process here; several processes would each keep their
    own counts. Keys use the direct client address, never forwarding headers,
    which any client can forge.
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
            attempts = self._recent(key, window)
            if len(attempts) >= limit:
                return max(1, math.ceil(attempts[-limit] + window - self.clock()))
            attempts.append(self.clock())
            self._attempts[key] = attempts
            if len(self._attempts) > MAX_KEYS:
                self._shrink(window)
            return None

    def clear(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)

    def _recent(self, key: str, window: float) -> deque[float]:
        attempts = self._attempts.pop(key, deque())
        cutoff = self.clock() - window
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if attempts:
            self._attempts[key] = attempts  # Reinserted last: most recently used.
        return attempts

    def _shrink(self, window: float) -> None:
        cutoff = self.clock() - window
        for key in [k for k, v in self._attempts.items() if v[-1] <= cutoff]:
            del self._attempts[key]
        excess = len(self._attempts) - MAX_KEYS // 2
        for key in list(self._attempts)[: max(0, excess)]:
            del self._attempts[key]


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def too_many_attempts(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=429, detail=detail, headers={"Retry-After": str(retry_after)}
    )
