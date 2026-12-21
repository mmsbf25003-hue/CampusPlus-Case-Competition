"""Public-site behaviour over real HTTP: separate browsers, sign-in callback,
expiry, invalid requests, sample mode and hosting headers. Swiggy is faked."""
import gzip
import json
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit, urlencode

from server import CALLBACK
from test_oauth import FakeSwiggy
from web_helpers import Clock, PUBLIC, Site


class TwoUserSwiggy(FakeSwiggy):
    """Fake Swiggy that answers per user: the bearer token decides whose data comes back."""
    def __init__(self):
        super().__init__()
        self.exchanges, self.food_calls, self.registrations = [], [], 0

    def open(self, req, timeout):
        payload = json.loads(req.data)
        url = urlsplit(req.full_url)
        if url.path == "/auth/register":
            self.registrations += 1
        if url.path == "/auth/token" and payload.get("grant_type") == "authorization_code":
            if self.errors:
                return super().open(req, timeout)
            self.exchanges.append(payload["code"])
            return self.as_json({"access_token": "tok-" + payload["code"], "refresh_token": "ref-" + payload["code"], "expires_in": 3600})
        if url.path == "/food" and payload.get("method") == "tools/call":
            bearer = req.get_header("Authorization")
            user = bearer.split("tok-", 1)[1]
            name, a = payload["params"]["name"], payload["params"]["arguments"]
            self.food_calls.append((user, name))
            if name == "get_addresses":
                data = {"addresses": [{"id": "addr-" + user, "addressTag": user.title() + " Campus"}]}
            elif name == "search_restaurants":
                assert a["addressId"] == "addr-" + user, "address from another user was used"
                data = {"restaurants": [{"id": "rest-" + user, "name": user.title() + " Biryani House", "availabilityStatus": "OPEN"}]}
            else:
                assert a["restaurantId"] == "rest-" + user, "restaurant from another user was used"
                data = {"restaurant": {"id": a["restaurantId"], "isOpen": True},
                        "categories": [{"name": "Mains", "items": [{"itemId": "i1", "name": user.title() + " Special", "price": 200, "isVeg": True, "inStock": 1}]}]}
            return self.as_json({"jsonrpc": "2.0", "id": payload["id"], "result": {
                "structuredContent": data, "isError": False, "content": [{"type": "text", "text": "ok"}]}})
        return super().open(req, timeout)


class PublicCase(unittest.TestCase):
    public = PUBLIC

    def setUp(self):
        self.clock = Clock()
        self.site = Site(self.public, clock=self.clock)
        self.addCleanup(self.site.stop)
        self.swiggy = TwoUserSwiggy()
        fake = patch("swiggy.build_opener", return_value=self.swiggy)
        fake.start()
        self.addCleanup(fake.stop)

    def open_page(self):
        b = self.site.browser()
        self.assertEqual(b.get("/").status, 200)
        return b

    def live_search(self, b, query="biryani"):
        addr = b.api("addresses", {"mode": "production"})["addresses"][0]
        found = b.api("search", {"mode": "production", "address": addr["ref"], "query": query})
        menu = b.api("menu", {"mode": "production", "restaurant": found["restaurants"][0]["ref"]})
        return addr, found, menu


class TwoBrowsers(PublicCase):
    def test_each_browser_gets_its_own_secure_cookie(self):
        a, b = self.site.browser(), self.site.browser()
        ra, rb = a.get("/"), b.get("/")
        self.assertNotEqual(a.cookie, b.cookie)
        self.assertGreaterEqual(len(a.cookie), 43)
        cookie = a.header(ra, "Set-Cookie")[0]
        for part in ("__Host-cp_session=", "HttpOnly", "Secure", "SameSite=Lax", "Path=/"):
            self.assertIn(part, cookie)
        self.assertNotIn("Domain", cookie)
        self.assertEqual(len(self.site.server.sessions), 2)
        again = a.get("/")                                     # a returning browser keeps its session
        self.assertEqual(a.header(again, "Set-Cookie"), [])
        self.assertEqual(len(self.site.server.sessions), 2)

    def test_sample_state_is_not_shared(self):
        a, b = self.open_page(), self.open_page()
        a.api("sample")
        self.assertTrue(a.api("status")["connected"])
        self.assertFalse(b.api("status")["connected"])
        b.api("search", {"mode": "sample", "address": "x", "query": "pizza"}, want=400)

    def test_live_data_tokens_and_references_stay_separate(self):
        a, b = self.open_page(), self.open_page()
        a.login("alpha")
        b.login("bravo")
        addr_a, found_a, menu_a = self.live_search(a)
        addr_b, found_b, menu_b = self.live_search(b)
        self.assertEqual(addr_a["name"], "Alpha Campus")
        self.assertEqual(addr_b["name"], "Bravo Campus")
        self.assertEqual(menu_a["items"][0]["name"], "Alpha Special")
        self.assertEqual(menu_b["items"][0]["name"], "Bravo Special")
        # Every Swiggy call used only the token of the browser that asked.
        self.assertEqual({u for u, _ in self.swiggy.food_calls}, {"alpha", "bravo"})
        self.assertEqual(self.swiggy.exchanges, ["alpha", "bravo"])
        # B cannot use A's references.
        b.api("search", {"mode": "production", "address": addr_a["ref"], "query": "x"}, want=400)
        b.api("menu", {"mode": "production", "restaurant": found_a["restaurants"][0]["ref"]}, want=400)
        # Disconnecting A leaves B signed in.
        a.api("disconnect")
        self.assertFalse(a.api("status")["connected"])
        self.assertTrue(b.api("status")["connected"])
        self.live_search(b)

    def test_nothing_secret_ever_reaches_a_browser(self):
        a = self.open_page()
        a.login("alpha")
        self.live_search(a)
        seen = a.everything_seen()
        for secret in (b"tok-alpha", b"ref-alpha", b"addr-alpha", b"rest-alpha", b"code_verifier"):
            self.assertNotIn(secret, seen)
        self.assertNotIn(b"alpha", b"".join(h.encode() for r in a.seen for k, h in r.headers if k.lower() == "set-cookie"))

    def test_sharing_a_cookie_is_the_only_way_to_share_state(self):
        a = self.open_page()
        a.login("alpha")
        thief = self.site.browser()
        thief.get("/")
        thief.api("status")
        self.assertFalse(thief.api("status")["connected"])      # a different cookie sees nothing
        thief.cookie = "A" * 43                                 # guessed cookie
        thief.api("status", want=403)

    def test_registration_with_swiggy_is_shared_not_repeated(self):
        for code in ("alpha", "bravo", "charlie"):
            self.open_page().login(code)
        self.assertEqual(self.swiggy.registrations, 1)


class OAuthCallback(PublicCase):
    def test_redirect_uri_is_the_public_callback(self):
        b = self.open_page()
        url = b.api("connect", {"mode": "production"})["authorize"]
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.assertEqual(q["redirect_uri"], "https://campusplus.example/oauth/callback")
        self.assertEqual(q["code_challenge_method"], "S256")
        reg = [p for ev, p, _ in self.swiggy.sent if ev == "/auth/register"][0]
        self.assertEqual(reg["redirect_uris"], ["https://campusplus.example/oauth/callback"])
        self.assertEqual(b.api("status")["callback"], "https://campusplus.example/oauth/callback")

    def test_good_callback_signs_in_and_rotates_the_session_id(self):
        b = self.open_page()
        old = b.cookie
        state, r = b.login("alpha")
        self.assertEqual((r.status, b.header(r, "Location")), (303, ["/#swiggy"]))
        self.assertNotEqual(b.cookie, old)
        self.assertTrue(b.api("status")["connected"])
        stale = self.site.browser()
        stale.cookie = old
        stale.api("status", want=403)                           # the pre-login ID no longer works

    def test_wrong_state_is_refused_and_nothing_is_exchanged(self):
        b = self.open_page()
        b.api("connect", {"mode": "production"})
        r = b.get(CALLBACK + "?" + urlencode({"code": "alpha", "state": "forged"}))
        self.assertEqual(r.status, 303)
        s = b.api("status")
        self.assertEqual((s["connected"], s["notice"]), (False, "invalid_state"))
        self.assertEqual(self.swiggy.exchanges, [])

    def test_one_browsers_state_cannot_sign_in_another(self):
        victim, attacker = self.open_page(), self.open_page()
        victim.api("connect", {"mode": "production"})
        url = attacker.api("connect", {"mode": "production"})["authorize"]
        attacker_state = parse_qs(urlsplit(url).query)["state"][0]
        victim.get(CALLBACK + "?" + urlencode({"code": "attacker-code", "state": attacker_state}))
        self.assertFalse(victim.api("status")["connected"])
        self.assertEqual(self.swiggy.exchanges, [])

    def test_callback_without_a_session_is_harmless(self):
        b = self.site.browser()
        r = b.get(CALLBACK + "?" + urlencode({"code": "alpha", "state": "whatever"}))
        self.assertEqual((r.status, b.header(r, "Location")), (303, ["/#swiggy"]))
        self.assertIn("Secure", b.header(r, "Set-Cookie")[0])
        s = b.api("status")
        self.assertEqual((s["connected"], s["notice"]), (False, "invalid_state"))
        self.assertEqual(self.swiggy.exchanges, [])

    def test_replayed_callback_and_denial(self):
        b = self.open_page()
        state, _ = b.login("alpha")
        b.get(CALLBACK + "?" + urlencode({"code": "alpha2", "state": state}))
        self.assertEqual(self.swiggy.exchanges, ["alpha"])      # second use of the same state did nothing
        c = self.open_page()
        url = c.api("connect", {"mode": "production"})["authorize"]
        st = parse_qs(urlsplit(url).query)["state"][0]
        c.get(CALLBACK + "?" + urlencode({"error": "access_denied", "state": st}))
        s = c.api("status")
        self.assertEqual((s["connected"], s["notice"]), (False, "denied"))

    def test_malformed_callbacks_do_not_crash(self):
        b = self.open_page()
        b.api("connect", {"mode": "production"})
        for q in ("", "?state=a&state=b", "?code=1&code=2&state=x", "?" + "a=1&" * 40, "?state=%FF%FE"):
            self.assertEqual(b.get(CALLBACK + q).status, 303)
        self.assertEqual(b.get("/").status, 200)


class LiveFailureNeverBecomesSample(PublicCase):
    def test_failed_sign_in_shows_an_error_and_sample_still_works(self):
        b = self.open_page()
        url = b.api("connect", {"mode": "production"})["authorize"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        self.swiggy.errors = [400]                              # Swiggy refuses the code exchange
        b.get(CALLBACK + "?" + urlencode({"code": "alpha", "state": state}))
        s = b.api("status")
        self.assertEqual((s["connected"], s["mode"], s["notice"]), (False, "production", "sign_in"))
        b.api("addresses", {"mode": "production"}, want=400)   # no silent switch to sample data
        data = b.api("sample")                                   # and the user can go back to the sample
        self.assertEqual(data["mode"], "sample")

    def test_sample_mode_needs_no_swiggy_at_all(self):
        def boom(*a, **k):
            raise URLError("Swiggy unreachable")
        self.swiggy.open = boom
        b = self.open_page()
        data = b.api("sample")
        self.assertEqual(data["mode"], "sample")
        found = b.api("search", {"mode": "sample", "address": data["addresses"][0]["ref"], "query": "pizza"})
        self.assertEqual([r["name"] for r in found["restaurants"]], ["Domino’s"])
        self.assertEqual(found["restaurants"][0]["demoKey"], "pizza")
        menu = b.api("menu", {"mode": "sample", "restaurant": found["restaurants"][0]["ref"]})
        self.assertEqual([i["name"] for i in menu["items"]], ["Veggie Pizza", "Garlic Bread", "Baked Pasta"])
        self.assertEqual(menu["mode"], "sample")

    def test_live_results_are_never_marked_as_sample(self):
        b = self.open_page()
        b.login("alpha")
        _, found, menu = self.live_search(b)
        self.assertEqual((found["mode"], menu["mode"]), ("production", "production"))
        self.assertNotIn("demoKey", found["restaurants"][0])


class Expiry(PublicCase):
    def test_idle_session_expires_and_tokens_are_wiped(self):
        b = self.open_page()
        b.login("alpha")
        app = next(iter(self.site.server.sessions.items.values())).app
        self.clock.advance(29 * 60)
        self.assertTrue(b.api("status")["connected"])           # activity keeps it alive
        self.clock.advance(29 * 60)
        self.assertTrue(b.api("status")["connected"])
        self.clock.advance(31 * 60)
        r = b.request("POST", "/api/status", {})
        self.assertEqual((r.status, r.json), (403, {"error": "session"}))
        self.assertIsNone(app.client)                            # signed out, tokens gone
        self.assertEqual(b.api("status")["connected"], False)    # fresh cookie was issued with the 403

    def test_session_has_a_maximum_life(self):
        b = self.open_page()
        b.api("sample")
        for _ in range(17):                                      # active every 29 min for 8h13m
            self.clock.advance(29 * 60)
            r = b.request("POST", "/api/status", {})
            if r.status == 403:
                break
        self.assertEqual(r.status, 403)

    def test_sweep_clears_forgotten_sessions(self):
        for _ in range(4):
            self.open_page()
        self.clock.advance(31 * 60)
        self.site.server.sessions.sweep()
        self.assertEqual(len(self.site.server.sessions), 0)


class InvalidRequests(PublicCase):
    def test_bad_requests_are_refused_cleanly(self):
        b = self.open_page()
        cases = [
            ("not json", dict(raw="{nope"), 400),
            ("json list", dict(raw="[1,2]"), 400),
            ("empty body", dict(raw=""), 400),
            ("too long", dict(raw="{}", headers={"Content-Length": "5000"}), 400),
            ("text type", dict(raw="{}", headers={"Content-Type": "text/plain"}), 403),
            ("form type", dict(raw="a=1", headers={"Content-Type": "application/x-www-form-urlencoded"}), 403),
        ]
        for name, kw, want in cases:
            with self.subTest(name):
                self.assertEqual(b.request("POST", "/api/status", **kw).status, want)
        for route in ("place_order", "update_food_cart", "Status", "a" * 40, "../etc", "sta%20tus"):
            with self.subTest(route):
                self.assertIn(b.request("POST", "/api/" + route, {}).status, (400, 404))
        self.assertEqual(b.request("POST", "/other", {}).status, 404)
        self.assertEqual(b.get("/api/status").status, 404)       # API is POST only

    def test_bad_arguments(self):
        b = self.open_page()
        b.api("connect", {"mode": "evil"}, want=400)
        b.api("connect", {"mode": 5}, want=400)
        b.api("connect", {}, want=400)
        data = b.api("sample")
        ref = data["addresses"][0]["ref"]
        for q in ("", "   ", "x" * 76, 7, None, ["a"], "bell\x07"):
            b.api("search", {"mode": "sample", "address": ref, "query": q}, want=400)
        for a in (None, 5, "", {"x": 1}, "x" * 101):
            b.api("search", {"mode": "sample", "address": a, "query": "pizza"}, want=400)
        b.api("search", {"mode": "production", "address": ref, "query": "pizza"}, want=400)   # wrong mode for this session
        b.api("menu", {"mode": "sample", "restaurant": "nope"}, want=400)
        b.api("more", {"mode": "sample", "tool": "get_addresses"}, want=400)

    def test_unauthorised_origins_are_refused(self):
        b = self.open_page()
        for overrides in ({"Origin": "https://evil.example"}, {"Origin": "http://campusplus.example"},
                          {"Origin": None}, {"Origin": "null"}, {"X-CampusPlus": "0"}, {"X-CampusPlus": None},
                          {"Host": "evil.example"}):
            with self.subTest(overrides):
                self.assertEqual(b.request("POST", "/api/status", {}, overrides).status, 403)

    def test_request_limit(self):
        b = self.open_page()
        codes = [b.request("POST", "/api/status", {}).status for _ in range(125)]
        self.assertEqual(codes[:120], [200] * 120)
        self.assertEqual(set(codes[120:]), {429})


class HostingBehaviour(PublicCase):
    def test_healthz(self):
        b = self.site.browser()
        for host in (self.site.config.host, "10.0.0.7:10000", "anything.internal"):
            r = b.get("/healthz", headers={"Host": host})
            self.assertEqual((r.status, r.json), (200, {"status": "ok"}))
            self.assertEqual(b.header(r, "Set-Cookie"), [])
        self.assertEqual(b.request("HEAD", "/healthz").status, 200)
        self.assertEqual(len(self.site.server.sessions), 0)       # health checks never create sessions

    def test_wrong_host_and_forwarded_headers_are_ignored(self):
        b = self.site.browser()
        self.assertEqual(b.get("/", headers={"Host": "evil.example"}).status, 403)
        r = b.get("/", headers={"Host": "evil.example", "X-Forwarded-Host": "campusplus.example", "Forwarded": "host=campusplus.example"})
        self.assertEqual(r.status, 403)
        r = b.get("/", headers={"X-Forwarded-Proto": "http", "X-Forwarded-Host": "evil.example"})
        self.assertEqual(r.status, 200)
        self.assertIn("Secure", b.header(r, "Set-Cookie")[0])    # security comes from APP_BASE_URL, not headers

    def test_security_headers(self):
        r = self.site.browser().get("/")
        h = {k.lower(): v for k, v in r.headers}
        self.assertEqual(h["strict-transport-security"], "max-age=31536000")
        self.assertIn("frame-ancestors 'none'", h["content-security-policy"])
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertEqual(h["cache-control"], "no-store")

    def test_page_is_served_and_gzip_matches(self):
        b = self.site.browser()
        plain = b.get("/", headers={"Accept-Encoding": "identity"})
        self.assertIn(b"Swiggy MCP", plain.body)
        zipped = b.get("/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(gzip.decompress(zipped.body), plain.body)
        self.assertLess(len(zipped.body), len(plain.body))

    def test_only_the_app_is_served(self):
        b = self.open_page()
        for path in ("/server.py", "/swiggy.py", "/config.py", "/sample.json", "/.env", "/tests/test_app.py",
                     "/CampusPlus.html", "/..%2fserver.py", "/%2e%2e/server.py", "/x" * 10):
            self.assertEqual(b.get(path).status, 404, path)
        self.assertEqual(b.get("/?" + "a" * 5000).status, 414)


class LocalDevelopment(unittest.TestCase):
    def test_plain_http_localhost_still_works_without_secure_cookie(self):
        site = Site()
        self.addCleanup(site.stop)
        b = site.browser()
        r = b.get("/")
        cookie = b.header(r, "Set-Cookie")[0]
        self.assertTrue(cookie.startswith("cp_session="))
        self.assertIn("HttpOnly", cookie)
        self.assertNotIn("Secure", cookie)
        self.assertEqual(b.header(r, "Strict-Transport-Security"), [])
        self.assertEqual(b.api("sample")["mode"], "sample")
        self.assertEqual(b.api("status")["callback"], f"http://localhost:{site.port}/oauth/callback")


if __name__ == "__main__":
    unittest.main()
