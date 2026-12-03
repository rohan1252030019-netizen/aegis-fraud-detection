"""AEGIS - Distributed Redis-backed sliding/window rate limiter with safe in-process fallback."""
from __future__ import annotations

import threading
import time
from typing import Optional

from redis import Redis

from app.core.config import settings


class RateLimiter:
    """Rate limiter backed by Redis when reachable, else thread-safe in-process store."""

    def __init__(self, namespace: str = "login"):
        self.namespace = namespace
        self._lock = threading.Lock()
        self._buckets: dict[str, list[float]] = {}
        self._redis: Optional[Redis] = None
        self._redis_checked_at: float = 0.0

    def _client(self) -> Optional[Redis]:
        now = time.monotonic()
        if self._redis is not None:
            return self._redis
        if now - self._redis_checked_at < 30.0:
            return None
        self._redis_checked_at = now
        try:
            client = Redis.from_url(
                settings.redis_url(settings.REDIS_DB),
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            if client.ping():
                self._redis = client
                return self._redis
            client.close()
        except Exception:  # noqa: BLE001
            self._redis = None
        return None

    def _redis_key(self, key: str) -> str:
        return f"aegis:rl:{self.namespace}:{key}"

    def is_limited(self, key: str, *, max_attempts: int, window_seconds: int) -> bool:
        client = self._client()
        if client is not None:
            try:
                raw = client.get(self._redis_key(key))
                if raw is not None and int(raw) >= max_attempts:
                    return True
                return False
            except Exception:  # noqa: BLE001
                self._redis = None

        now = time.monotonic()
        with self._lock:
            recent = [ts for ts in self._buckets.get(key, []) if now - ts < float(window_seconds)]
            self._buckets[key] = recent
            return len(recent) >= max_attempts

    def record(self, key: str, *, window_seconds: int) -> int:
        client = self._client()
        if client is not None:
            try:
                rkey = self._redis_key(key)
                count = int(client.incr(rkey))
                if count == 1:
                    client.expire(rkey, max(1, int(window_seconds)))
                return count
            except Exception:  # noqa: BLE001
                self._redis = None

        now = time.monotonic()
        with self._lock:
            recent = [ts for ts in self._buckets.get(key, []) if now - ts < float(window_seconds)]
            recent.append(now)
            self._buckets[key] = recent
            return len(recent)

    def clear(self, key: str) -> None:
        client = self._client()
        if client is not None:
            try:
                client.delete(self._redis_key(key))
            except Exception:  # noqa: BLE001
                self._redis = None
        with self._lock:
            self._buckets.pop(key, None)

    def reset_all(self) -> None:
        with self._lock:
            self._buckets.clear()
        client = self._client()
        if client is not None:
            try:
                keys = list(client.scan_iter(match=f"aegis:rl:{self.namespace}:*", count=200))
                if keys:
                    client.delete(*keys)
            except Exception:  # noqa: BLE001
                pass
