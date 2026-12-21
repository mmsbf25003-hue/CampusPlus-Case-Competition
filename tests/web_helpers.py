"""Shared test tools: start a real Campus+ server and act like separate browsers."""
import http.client
import json
import threading
from collections import namedtuple
from urllib.parse import parse_qs, urlencode, urlsplit

import config as cfg
from server import CampusServer, CALLBACK

PUBLIC = "https://campusplus.example"


class Clock:
    """Fake clock so expiry tests do not need to wait."""
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class Resp(namedtuple("Resp", "status headers body")):
    @property
    def json(self):
        return json.loads(self.body)


class Site:
    """A real server on a random local port. `public` makes it behave like the
    https Render site (https Host/Origin, Secure cookie) while still listening on plain local http."""
    def __init__(self, public=None, clock=None):
        boot = cfg.from_env({"APP_BASE_URL": public or "http://localhost:1"}, port_override=0, bind_override="127.0.0.1")
        kw = {"clock": clock} if clock else {}
        self.server = CampusServer(boot, **kw)
        self.port = self.server.server_port
        self.config = cfg.from_env({"APP_BASE_URL": public or f"http://localhost:{self.port}"},
                                   port_override=self.port, bind_override="127.0.0.1")
        self.server.config = self.config
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def browser(self):
        return Browser(self)


class Browser:
    """One browser: its own cookie jar. Keeps every response so tests can scan for leaks."""
    def __init__(self, site):
        self.site, self.cookie, self.seen = site, None, []

    def request(self, method, path, payload=None, headers=None, raw=None):
        c = self.site.config
        hdr = {"Host": c.host}
        if method == "POST":
            hdr.update({"Origin": c.origin, "Content-Type": "application/json", "X-CampusPlus": "1"})
        if self.cookie:
            hdr["Cookie"] = f"{c.cookie_name}={self.cookie}"
        hdr.update(headers or {})
        hdr = {k: v for k, v in hdr.items() if v is not None}
        body = raw if raw is not None else (None if payload is None else json.dumps(payload))
        conn = http.client.HTTPConnection("127.0.0.1", self.site.port, timeout=5)
        conn.request(method, path, body, hdr)
        r = conn.getresponse()
        resp = Resp(r.status, r.getheaders(), r.read())
        conn.close()
        for k, v in resp.headers:
            if k.lower() == "set-cookie" and v.startswith(c.cookie_name + "="):
                self.cookie = v.split(";", 1)[0].split("=", 1)[1]
        self.seen.append(resp)
        return resp

    def header(self, resp, name):
        return [v for k, v in resp.headers if k.lower() == name.lower()]

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def api(self, route, body=None, want=200, **kw):
        r = self.request("POST", "/api/" + route, {} if body is None else body, **kw)
        assert r.status == want, (route, r.status, r.body)
        return r.json

    def login(self, code):
        """Run the sign-in round trip: connect, then the callback Swiggy would send."""
        url = self.api("connect", {"mode": "production"})["authorize"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        return state, self.get(CALLBACK + "?" + urlencode({"code": code, "state": state}))

    def everything_seen(self):
        return b"\n".join(b"%d %r %s" % (r.status, r.headers, r.body) for r in self.seen)
