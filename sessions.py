"""Server-side browser sessions for Campus+. Python 3.10+, standard library only.

Each browser gets its own random session ID in a cookie. The ID maps to one
private App object (its own Swiggy client, tokens, address and paging state).
Everything is held in memory in this process:

* Restarting, redeploying or a Render free-plan sleep erases all sessions.
  People simply open the site again and sign in again.
* Run exactly one instance. Two instances would not share sessions.

Only a SHA-256 hash of each ID is used as the dictionary key.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import OrderedDict, deque


def _key(sid: str) -> str:
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


class Session:
    __slots__ = ("app", "created", "seen", "hits")

    def __init__(self, app, now):
        self.app = app
        self.created = self.seen = now
        self.hits = deque()

    def allow(self, now, limit=120, window=60.0):
        """Small per-session request limit, so one browser cannot flood Swiggy."""
        while self.hits and now - self.hits[0] > window:
            self.hits.popleft()
        if len(self.hits) >= limit:
            return False
        self.hits.append(now)
        return True


def _wipe(session):
    client = getattr(session.app, "client", None)
    if client is not None:
        try:
            client.clear()
        except Exception:
            pass
    session.app.client = None


class SessionStore:
    def __init__(self, factory, idle=1800, max_age=28800, max_sessions=5000, clock=time.monotonic):
        self.factory, self.idle, self.max_age = factory, idle, max_age
        self.max_sessions, self.clock = max_sessions, clock
        self.items = OrderedDict()          # least recently used first
        self.lock = threading.RLock()
        self.last_sweep = clock()

    def _dead(self, s, now):
        return now - s.seen > self.idle or now - s.created > self.max_age

    def create(self):
        with self.lock:
            now = self.clock()
            self._sweep(now)
            while len(self.items) >= self.max_sessions:
                _wipe(self.items.popitem(last=False)[1])
            sid = secrets.token_urlsafe(32)          # 256 random bits
            self.items[_key(sid)] = Session(self.factory(), now)
            return sid, self.items[_key(sid)]

    def get(self, sid):
        """Return the live session for this ID, or None. Touches its idle timer."""
        if not isinstance(sid, str) or not 20 <= len(sid) <= 128:
            return None
        with self.lock:
            now = self.clock()
            if now - self.last_sweep > 60:
                self._sweep(now)
            k = _key(sid)
            s = self.items.get(k)
            if s is None:
                return None
            if self._dead(s, now):
                _wipe(self.items.pop(k))
                return None
            s.seen = now
            self.items.move_to_end(k)
            return s

    def rotate(self, sid):
        """Give a live session a new ID (used right after sign-in). Old ID stops working."""
        with self.lock:
            s = self.get(sid)
            if s is None:
                return None, None
            del self.items[_key(sid)]
            new = secrets.token_urlsafe(32)
            self.items[_key(new)] = s
            return new, s

    def destroy(self, sid):
        with self.lock:
            s = self.items.pop(_key(sid), None) if isinstance(sid, str) else None
            if s:
                _wipe(s)

    def sweep(self):
        with self.lock:
            self._sweep(self.clock())

    def _sweep(self, now):
        self.last_sweep = now
        for k in [k for k, s in self.items.items() if self._dead(s, now)]:
            _wipe(self.items.pop(k))

    def __len__(self):
        with self.lock:
            return len(self.items)
