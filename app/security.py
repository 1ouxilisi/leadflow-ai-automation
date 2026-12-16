from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


class RateLimiter:
    """Small in-process sliding-window limiter (single-process deployments only)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def check(self, key: str) -> None:
        limit = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))
        if limit <= 0:
            return
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            cutoff = now - 60.0
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(60.0 - (now - bucket[0]))) if bucket else 60
                raise HTTPException(
                    status_code=429,
                    detail="rate limit exceeded",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def add_body_size_limit(app) -> None:
    @app.middleware("http")
    async def _limit_body_size(request: Request, call_next):
        try:
            limit = int(os.getenv("MAX_BODY_BYTES", "131072"))
        except ValueError:
            limit = 131072
        raw_length = request.headers.get("content-length")
        if raw_length and raw_length.isdigit() and int(raw_length) > limit:
            return JSONResponse(status_code=413, content={"detail": "request body too large"})
        return await call_next(request)