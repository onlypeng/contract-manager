"""Tiny in-process sliding-window rate limiter.

Used to cap expensive template render / PDF conversion endpoints per user.
A single-process deployment is the supported topology; behind multiple
workers each worker keeps its own window, which still bounds per-connection
abuse without adding an external dependency.
"""
import threading
import time
from collections import defaultdict, deque

_LOCK = threading.Lock()
_BUCKETS = defaultdict(deque)
_LAST_SWEEP = 0.0


def check_rate_limit(key, limit, window_seconds):
    """Record one hit for ``key`` and return ``(allowed, retry_after)``.

    ``limit <= 0`` disables limiting. Expired entries are evicted lazily.
    """
    global _LAST_SWEEP
    if not limit or limit <= 0:
        return True, 0
    now = time.monotonic()
    cutoff = now - window_seconds
    with _LOCK:
        bucket = _BUCKETS[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
            return False, retry_after
        bucket.append(now)
        # Opportunistic sweep so one-off keys do not accumulate forever.
        if now - _LAST_SWEEP > 300:
            _LAST_SWEEP = now
            for stale in [k for k, q in _BUCKETS.items() if not q or q[-1] <= cutoff]:
                _BUCKETS.pop(stale, None)
        return True, 0


def reset_rate_limits():
    """Clear all buckets (used by tests)."""
    with _LOCK:
        _BUCKETS.clear()
