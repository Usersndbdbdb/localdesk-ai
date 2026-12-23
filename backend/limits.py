"""Stdlib rate limiting, bounded concurrency, and queue-capped HTTP server.

Tuned for modest hardware (12 GB RAM, Intel i3 CPU) with strictly bounded
in-memory tracking tables and fixed upper limits on worker threads and queue depth.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from typing import Any, Iterator

DEFAULT_MAX_WORKERS = 12
DEFAULT_MAX_QUEUE_SIZE = 24
DEFAULT_MAX_ACTIVE_PER_CLIENT = 4
DEFAULT_MAX_CHAT_GLOBAL = 2
DEFAULT_MAX_CHAT_PER_CLIENT = 1
DEFAULT_MAX_HEAVY_MEDIA_GLOBAL = 1
DEFAULT_RATE_LIMIT_RPM = 120
DEFAULT_AUTH_RATE_LIMIT_RPM = 10
DEFAULT_CHAT_RATE_LIMIT_RPM = 20
DEFAULT_MAX_TRACKED_CLIENTS = 1024

DEFAULT_LIMITS: dict[str, int] = {
    "max_workers": DEFAULT_MAX_WORKERS,
    "max_queue_size": DEFAULT_MAX_QUEUE_SIZE,
    "max_active_per_client": DEFAULT_MAX_ACTIVE_PER_CLIENT,
    "max_chat_global": DEFAULT_MAX_CHAT_GLOBAL,
    "max_chat_per_client": DEFAULT_MAX_CHAT_PER_CLIENT,
    "max_heavy_media_global": DEFAULT_MAX_HEAVY_MEDIA_GLOBAL,
    "rate_limit_rpm": DEFAULT_RATE_LIMIT_RPM,
    "auth_rate_limit_rpm": DEFAULT_AUTH_RATE_LIMIT_RPM,
    "chat_rate_limit_rpm": DEFAULT_CHAT_RATE_LIMIT_RPM,
    "max_tracked_clients": DEFAULT_MAX_TRACKED_CLIENTS,
}

_OVERLOAD_BODY = b'{"error":"Server busy. Please retry shortly."}'
_OVERLOAD_RESPONSE = (
    b"HTTP/1.1 503 Service Unavailable\r\n"
    b"Content-Type: application/json; charset=utf-8\r\n"
    + f"Content-Length: {len(_OVERLOAD_BODY)}\r\n".encode("ascii")
    + b"Retry-After: 2\r\n"
    b"Cache-Control: no-store\r\n"
    b"X-Content-Type-Options: nosniff\r\n"
    b"Connection: close\r\n\r\n"
    + _OVERLOAD_BODY
)


class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window rate limiter using monotonic timestamps."""

    def __init__(self, max_clients: int = DEFAULT_MAX_TRACKED_CLIENTS) -> None:
        self.max_clients = max(1, int(max_clients))
        self._lock = threading.Lock()
        # Maps (bucket, client_key) -> (window_sec, deque[monotonic_ts]) in LRU order.
        self._entries: OrderedDict[tuple[str, str], tuple[float, deque[float]]] = OrderedDict()

    def _evict_stale_locked(self, now: float) -> None:
        stale_keys = [
            key
            for key, (win_sec, dq) in self._entries.items()
            if not dq or dq[-1] <= (now - win_sec)
        ]
        for key in stale_keys:
            del self._entries[key]

    def allow(
        self,
        bucket: str,
        client_key: str,
        limit: int,
        window_sec: float = 60.0,
    ) -> tuple[bool, int]:
        """Check and record one request for ``(bucket, client_key)``.

        Returns ``(allowed, retry_after_sec)``.
        """
        window = max(0.001, float(window_sec))
        cap = int(limit)
        if cap <= 0:
            return False, max(1, int(math.ceil(window)))

        key = (str(bucket), str(client_key or "unknown"))
        now = time.monotonic()
        cutoff = now - window

        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                _old_win, dq = entry
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                self._entries[key] = (window, dq)
                self._entries.move_to_end(key)
            else:
                if len(self._entries) >= self.max_clients:
                    self._evict_stale_locked(now)
                    while len(self._entries) >= self.max_clients:
                        self._entries.popitem(last=False)
                dq = deque()
                self._entries[key] = (window, dq)

            if len(dq) >= cap:
                retry_after = max(1, int(math.ceil((dq[0] + window) - now)))
                return False, retry_after

            dq.append(now)
            return True, 0

    def tracked_count(self) -> int:
        with self._lock:
            return len(self._entries)


class ConcurrencyGuard:
    """Thread-safe global and per-client active request guard."""

    def __init__(self, max_global: int, max_per_client: int | None = None) -> None:
        self.max_global = max(1, int(max_global))
        if max_per_client is None:
            self.max_per_client = self.max_global
        else:
            self.max_per_client = max(1, int(max_per_client))
        self._lock = threading.Lock()
        self._active_global = 0
        self._active_per_client: dict[str, int] = {}

    def acquire(self, client_key: str) -> tuple[bool, str]:
        """Try to reserve a slot. Returns ``(acquired, reason)`` where reason is ``""``, ``"global"``, or ``"client"``."""
        key = str(client_key or "unknown")
        with self._lock:
            if self._active_global >= self.max_global:
                return False, "global"
            current = self._active_per_client.get(key, 0)
            if current >= self.max_per_client:
                return False, "client"
            self._active_global += 1
            self._active_per_client[key] = current + 1
            return True, ""

    def release(self, client_key: str) -> None:
        key = str(client_key or "unknown")
        with self._lock:
            current = self._active_per_client.get(key, 0)
            if current <= 0:
                return
            if current == 1:
                del self._active_per_client[key]
            else:
                self._active_per_client[key] = current - 1
            if self._active_global > 0:
                self._active_global -= 1

    @contextmanager
    def slot(self, client_key: str) -> Iterator[tuple[bool, str]]:
        acquired, reason = self.acquire(client_key)
        try:
            yield acquired, reason
        finally:
            if acquired:
                self.release(client_key)

    @property
    def active_global(self) -> int:
        with self._lock:
            return self._active_global

    def active_for(self, client_key: str) -> int:
        key = str(client_key or "unknown")
        with self._lock:
            return self._active_per_client.get(key, 0)


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Queue-capped HTTP server that rejects overload with 503 without spawning a thread.

    Workers are started lazily up to ``max_workers`` and pull from an in-memory
    FIFO queue capped at ``max_queue_size``. When ``active + queued >= max_workers + max_queue_size``
    or the queue is full, the accept loop immediately replies HTTP 503 with
    ``Retry-After: 2`` and ``Connection: close``.
    """

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True
    timeout = 30

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[Any],
        bind_and_activate: bool = True,
        *,
        max_workers: int = DEFAULT_MAX_WORKERS,
        max_queue_size: int = DEFAULT_MAX_QUEUE_SIZE,
    ) -> None:
        self.max_workers = max(1, int(max_workers))
        self.max_queue_size = max(1, int(max_queue_size))
        self.request_queue_size = self.max_queue_size
        self.daemon_threads = True
        self.timeout = 30

        self._worker_sem = threading.BoundedSemaphore(self.max_workers)
        self._cond = threading.Condition(threading.Lock())
        self._queue: deque[tuple[Any, Any]] = deque()
        self._active_workers = 0
        self._waiting_count = 0
        self._started_workers = 0
        self._closing = False

        super().__init__(server_address, RequestHandlerClass, bind_and_activate=bind_and_activate)

    @staticmethod
    def _send_overloaded_503(request: Any) -> None:
        try:
            request.settimeout(2.0)
            request.sendall(_OVERLOAD_RESPONSE)
        except OSError:
            pass

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._closing:
                    self._cond.wait()
                if self._closing and not self._queue:
                    self._started_workers = max(0, self._started_workers - 1)
                    return
                request, client_address = self._queue.popleft()
                self._waiting_count = len(self._queue)
                self._active_workers += 1

            self._worker_sem.acquire()
            try:
                try:
                    request.settimeout(self.timeout)
                except OSError:
                    pass
                self.process_request_thread(request, client_address)
            finally:
                self._worker_sem.release()
                with self._cond:
                    self._active_workers = max(0, self._active_workers - 1)

    def process_request(self, request: Any, client_address: Any) -> None:
        item = (request, client_address)
        need_worker = False
        overloaded = False
        max_in_flight = self.max_workers + self.max_queue_size

        with self._cond:
            if (
                self._closing
                or (self._active_workers + self._waiting_count) >= max_in_flight
                or self._waiting_count >= self.max_queue_size
            ):
                overloaded = True
            else:
                self._queue.append(item)
                self._waiting_count = len(self._queue)
                if self._started_workers < self.max_workers and self._started_workers < (
                    self._active_workers + self._waiting_count
                ):
                    self._started_workers += 1
                    need_worker = True
                self._cond.notify()

        if overloaded:
            self._send_overloaded_503(request)
            self.shutdown_request(request)
            return

        if need_worker:
            worker = threading.Thread(
                target=self._worker_loop,
                name="localdesk-http-worker",
                daemon=True,
            )
            try:
                worker.start()
            except Exception:
                removed = False
                with self._cond:
                    self._started_workers = max(0, self._started_workers - 1)
                    try:
                        self._queue.remove(item)
                        removed = True
                    except ValueError:
                        pass
                    self._waiting_count = len(self._queue)
                if removed:
                    self._send_overloaded_503(request)
                    self.shutdown_request(request)

    def get_load_snapshot(self) -> dict[str, int]:
        with self._cond:
            return {
                "active_workers": self._active_workers,
                "waiting": self._waiting_count,
                "started_workers": self._started_workers,
                "max_workers": self.max_workers,
                "max_queue_size": self.max_queue_size,
            }

    def server_close(self) -> None:
        with self._cond:
            self._closing = True
            pending = list(self._queue)
            self._queue.clear()
            self._waiting_count = 0
            self._cond.notify_all()
        for req, _addr in pending:
            self.shutdown_request(req)
        super().server_close()
