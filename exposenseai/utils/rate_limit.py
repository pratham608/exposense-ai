"""A small in-memory rate limiter (Phase 10).

Used for two things:
  * login: lock an email for a while after too many wrong passwords
    (stops password guessing),
  * public form: limit submissions per form (stops spam, and stops one bot
    from flooding a business owner's WhatsApp).

Limits: the counters live in the memory of the running app, so they reset when
the app restarts, and they are not shared if you run several app copies. For a
big public deployment use a shared store (e.g. Redis). For this project it is a
simple, dependency-free protection.
"""
import math
import threading
import time

_MAX_KEYS = 5000        # forget old keys beyond this, so memory cannot grow forever


class RateLimiter:
    """Allow at most `limit` events per `window_seconds` for each key."""

    def __init__(self, limit, window_seconds, clock=time.monotonic):
        self.limit = limit
        self.window = window_seconds
        self._clock = clock
        self._events = {}                 # key -> list of timestamps
        self._lock = threading.Lock()     # Streamlit serves users in threads

    def _recent(self, key, now):
        events = [t for t in self._events.get(key, []) if now - t < self.window]
        if events:
            self._events[key] = events
        else:
            self._events.pop(key, None)
        return events

    def _prune(self, now):
        if len(self._events) > _MAX_KEYS:
            for key in list(self._events):
                self._recent(key, now)

    def is_blocked(self, key):
        """True if `key` already used up its allowance (records nothing)."""
        with self._lock:
            return len(self._recent(key, self._clock())) >= self.limit

    def seconds_until_free(self, key):
        """How long until `key` may try again (0 if it is not blocked)."""
        with self._lock:
            now = self._clock()
            events = self._recent(key, now)
            if len(events) < self.limit:
                return 0
            return max(math.ceil(self.window - (now - events[0])), 1)

    def hit(self, key):
        """Record one event for `key`."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            self._events.setdefault(key, []).append(now)

    def allow(self, key):
        """Record an event and return True, or return False if over the limit."""
        with self._lock:
            now = self._clock()
            events = self._recent(key, now)
            if len(events) >= self.limit:
                return False
            self._prune(now)
            self._events.setdefault(key, []).append(now)
            return True

    def reset(self, key):
        with self._lock:
            self._events.pop(key, None)
