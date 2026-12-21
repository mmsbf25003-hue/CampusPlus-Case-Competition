"""Session store: randomness, expiry, cleanup, rotation and thread safety."""
import threading
import unittest

from sessions import SessionStore
from web_helpers import Clock


class FakeApp:
    def __init__(self):
        self.client = type("C", (), {"cleared": False, "clear": lambda s: setattr(s, "cleared", True)})()


class Store(unittest.TestCase):
    def make(self, **kw):
        self.clock = Clock()
        return SessionStore(FakeApp, clock=self.clock, **kw)

    def test_ids_are_long_random_and_unique(self):
        s = self.make()
        ids = {s.create()[0] for _ in range(500)}
        self.assertEqual(len(ids), 500)
        self.assertTrue(all(len(i) >= 43 for i in ids))          # 256 bits, url-safe base64

    def test_each_session_has_its_own_app(self):
        s = self.make()
        (a, sa), (b, sb) = s.create(), s.create()
        self.assertIsNot(sa.app, sb.app)
        self.assertIs(s.get(a).app, sa.app)
        self.assertIs(s.get(b).app, sb.app)

    def test_bad_ids_never_match(self):
        s = self.make()
        s.create()
        for bad in (None, "", "x", 5, b"bytes", "A" * 43, "A" * 500, ["list"]):
            self.assertIsNone(s.get(bad))

    def test_idle_expiry_and_activity_extends_life(self):
        s = self.make(idle=100, max_age=10000)
        sid, sess = s.create()
        for _ in range(5):                       # activity every 60 s keeps it alive past 100 s
            self.clock.advance(60)
            self.assertIsNotNone(s.get(sid))
        self.clock.advance(101)
        self.assertIsNone(s.get(sid))
        self.assertTrue(sess.app.client is None)                  # tokens wiped on expiry
        self.assertEqual(len(s), 0)

    def test_absolute_expiry_even_when_active(self):
        s = self.make(idle=100, max_age=300)
        sid, _ = s.create()
        for _ in range(4):
            self.clock.advance(80)
            s.get(sid)
        self.assertIsNone(s.get(sid))

    def test_sweep_removes_unused_sessions_and_wipes_clients(self):
        s = self.make(idle=100)
        apps = [s.create()[1].app for _ in range(5)]
        clients = [a.client for a in apps]
        self.clock.advance(200)
        s.sweep()
        self.assertEqual(len(s), 0)
        self.assertTrue(all(c.cleared for c in clients))

    def test_cap_evicts_least_recently_used(self):
        s = self.make(max_sessions=3)
        a, _ = s.create(); b, _ = s.create(); c, _ = s.create()
        s.get(a)                                  # a is now the freshest
        d, _ = s.create()                         # evicts b
        self.assertIsNone(s.get(b))
        for keep in (a, c, d):
            self.assertIsNotNone(s.get(keep))
        self.assertEqual(len(s), 3)

    def test_rotate_moves_state_and_kills_old_id(self):
        s = self.make()
        old, sess = s.create()
        new, moved = s.rotate(old)
        self.assertIsNot(new, old)
        self.assertIs(moved, sess)
        self.assertIsNone(s.get(old))
        self.assertIs(s.get(new), sess)
        self.assertEqual(s.rotate("nope-" * 10), (None, None))

    def test_destroy(self):
        s = self.make()
        sid, sess = s.create()
        s.destroy(sid)
        self.assertIsNone(s.get(sid))
        self.assertIsNone(sess.app.client)
        s.destroy("unknown")                      # harmless

    def test_request_limit_per_session(self):
        s = self.make()
        _, sess = s.create()
        self.assertTrue(all(sess.allow(self.clock(), limit=5) for _ in range(5)))
        self.assertFalse(sess.allow(self.clock(), limit=5))
        self.clock.advance(61)
        self.assertTrue(sess.allow(self.clock(), limit=5))

    def test_threads_can_create_and_read_at_once(self):
        s = self.make()
        out, errors = [], []

        def work():
            try:
                for _ in range(100):
                    sid, sess = s.create()
                    assert s.get(sid) is sess
                    out.append(sid)
            except Exception as e:                 # pragma: no cover
                errors.append(e)
        threads = [threading.Thread(target=work) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(len(set(out)), 1000)
        self.assertEqual(len(s), 1000)


if __name__ == "__main__":
    unittest.main()
