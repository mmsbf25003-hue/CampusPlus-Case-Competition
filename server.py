"""Campus+ server. Python 3.10+, standard library only.

Runs locally (http://localhost:8765) or as a public HTTPS site on Render.
Every browser gets its own private session; see sessions.py and config.py.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import webbrowser
from urllib.parse import urlsplit, parse_qs

import config as cfg
from food import normalize, next_params
from sessions import SessionStore
from swiggy import BASES, TOOLS, Problem, Client

ROOT = Path(__file__).resolve().parent
MIME = "application/json; charset=utf-8"
ADDR, SEARCH, MENU = "get_addresses", "search_restaurants", "get_restaurant_menu"
CALLBACK = cfg.CALLBACK_PATH
ROUTE = re.compile(r"[a-z_]{1,32}")


def note(message):
    """Minimal operator log. Never pass cookies, codes, tokens, queries or bodies."""
    print(message, file=sys.stderr, flush=True)


class ClientRegistry:
    """Shares Swiggy's public client_id between sessions (it is not a secret).

    Tokens are never shared. Only the registration made by /auth/register is,
    so each visitor does not trigger a new registration at Swiggy.
    """
    def __init__(self, ttl=6 * 3600, clock=time.monotonic):
        self.ttl, self.clock, self.items = ttl, clock, {}
        self.lock = threading.Lock()

    def get(self, mode, callback):
        with self.lock:
            hit = self.items.get((mode, callback))
            if hit and self.clock() - hit[1] < self.ttl:
                return hit[0]
            self.items.pop((mode, callback), None)
            return None

    def put(self, mode, callback, client_id):
        if isinstance(client_id, str) and client_id:
            with self.lock:
                self.items[(mode, callback)] = (client_id, self.clock())


class Fixtures:
    """Local sample transport using the same MCP handshake and result parser."""
    def __init__(self):
        self.data = json.loads((ROOT / "sample.json").read_text(encoding="utf-8"))

    def post(self, path, payload, headers):
        assert path == "/food" and "Authorization" not in headers
        method, args = payload["method"], payload.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": args["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "xim-sample", "version": "1.0.0"}}
        elif method == "notifications/initialized":
            return {}
        elif method == "tools/list":
            result = {"tools": [{"name": x, "description": "Read a sample result", "inputSchema": {"type": "object"}}
                                for x in sorted(TOOLS)]}
        elif method == "tools/call":
            name, a = args["name"], args["arguments"]
            if name == ADDR:
                data = {"addresses": [{"id": "demo-gate", "addressTag": "XIM Main Gate", "locality": "Jatni"}]}
            elif name == SEARCH:
                clean = lambda v: "".join(c for c in v.casefold() if c.isalnum())
                q = clean(a["query"])
                data = {"restaurants": [
                    {"id": k, "name": v["name"], "areaName": "Demo kitchen", "distanceKm": v["km"],
                     "availabilityStatus": "OPEN"}
                    for k, v in self.data.items()
                    if q in clean(v["name"]) or any(q in clean(i["name"]) for i in v["items"])
                ]}
            elif name == MENU and a["restaurantId"] in self.data:
                k = a["restaurantId"]
                data = {"restaurant": {"id": k, "name": self.data[k]["name"], "isOpen": True},
                        "categories": [{"name": "Dinner", "items": self.data[k]["items"]}]}
            else:
                raise Problem("blocked")
            # Match the Food MCP client guide. The summary is prose, not JSON.
            result = {"structuredContent": data, "isError": False,
                      "content": [{"type": "text", "text": "Local example for " + name}]}
        else:
            raise Problem("blocked")
        return {"jsonrpc": "2.0", "id": payload["id"], "result": result}


def text_arg(args, key, limit=100):
    v = args.get(key)
    if not isinstance(v, str) or not v.strip() or len(v) > limit or not v.isprintable():
        raise Problem("input")
    return v.strip()


class App:
    # One App per browser session. All data is held in memory and never shared.
    def __init__(self, origin=None, registry=None):
        # `origin` is the public site address. A bare port number still means
        # http://localhost:<port>, which keeps the original local usage and tests working.
        if origin is None or isinstance(origin, int):
            origin = f"http://localhost:{origin or cfg.DEFAULT_LOCAL_PORT}"
        self.origin = origin.rstrip("/")
        self.callback = self.origin + CALLBACK
        self.registry = registry or ClientRegistry()
        self.lock = threading.RLock()
        self.client = None
        self.notice = None
        self.reset_lists()

    def reset_lists(self):
        self.addresses, self.outlets, self.page, self.aliases = {}, {}, {}, {}
        self.address = None

    def start(self, env):
        self.reset_lists()
        self.notice = None
        if self.client and self.client.mode == env:
            self.client.clear()
        else:
            if self.client:
                self.client.clear()
            self.client = Client(env, self.callback, Fixtures() if env == "sample" else None)
            if env in BASES:
                self.client.client_id = self.registry.get(env, self.callback)

    def callback_result(self, params):
        if self.client is None or self.client.mode not in BASES:
            self.notice = "sign_in"
            return
        try:
            state, code = params.get("state", []), params.get("code", [])
            if len(state) != 1 or len(code) > 1:
                raise Problem("invalid_state")
            self.client.finish(state[0], code[0] if code else None, "error" in params)
            self.notice = None
        except Problem as e:
            self.notice = e.args[0]

    def list_data(self, tool, params):
        result = self.client.tool(tool, params)
        expected = {ADDR: "addresses", SEARCH: "restaurants", MENU: "categories"}[tool]
        if tool == MENU and expected not in result and isinstance(result.get("items"), list):
            result = {**result, "categories": [{"items": result["items"]}]}
        if not isinstance(result.get(expected), list):
            raise Problem("format", {ADDR: "ADDR-LIST", SEARCH: "SEARCH-LIST", MENU: "MENU-LIST"}[tool])
        metadata = result.get("restaurant")
        if tool == MENU and isinstance(metadata, dict):
            if metadata.get("id") is not None and str(metadata["id"]) != params["restaurantId"]:
                raise Problem("format", "MENU-ID")
            if metadata.get("isOpen") is False:
                raise Problem("closed")
        # Only expose local opaque references, short labels and selected menu fields.
        clean = normalize(tool, result)
        rows = next(iter(clean.values()))
        if tool == ADDR and not rows:
            if result[expected]:
                raise Problem("format", "ADDR-ID")
            pagination = result.get("pagination")
            total = pagination.get("total") if isinstance(pagination, dict) else None
            clean["noSavedAddresses"] = type(total) is int and total == 0
        target = self.addresses if tool == ADDR else self.outlets if tool == SEARCH else None
        for row in rows:
            raw_id = row.pop("id")
            if target is not None:
                ref = self.aliases.setdefault((tool, raw_id), secrets.token_urlsafe(12))
                row["ref"] = ref
                if tool == ADDR or row.get("open") is True:
                    target[ref] = raw_id
                elif tool == SEARCH:
                    target.pop(ref, None)
                if tool == SEARCH and self.client.mode == "sample":
                    row["demoKey"] = raw_id
        more = next_params(tool, result)
        if tool == MENU and result.get("hasMore") is True and not more:
            more = {"page": params.get("page", 1) + 1}
        if more and any(params.get(k) != v for k, v in more.items()):
            self.page[tool] = {**params, **more}
        else:
            self.page.pop(tool, None)
        return {**clean, "more": tool in self.page, "mode": self.client.mode, "tool": tool}

    def action(self, route, args):
        if route == "status":
            notice, self.notice = self.notice, None
            return {"connected": bool(self.client and self.client.ready),
                    "mode": self.client.mode if self.client else None, "notice": notice,
                    "callback": self.callback}
        if route == "disconnect":
            if self.client:
                self.client.clear()
            self.client = self.notice = None
            self.reset_lists()
            return {"connected": False}
        if route == "connect":
            mode = text_arg(args, "mode")
            if mode not in BASES:
                raise Problem("input")
            self.start(mode)
            url = self.client.begin()
            self.registry.put(mode, self.callback, self.client.client_id)
            return {"authorize": url}
        if route == "sample":
            self.start("sample")
            self.client.initialize()
            return self.list_data(ADDR, {"page": 1, "pageSize": 10})
        if not self.client or not self.client.ready:
            raise Problem("sign_in")
        if args.get("mode") != self.client.mode:
            raise Problem("session")
        if route == "more":
            tool = text_arg(args, "tool")
            if tool not in self.page:
                raise Problem("session")
            return self.list_data(tool, self.page[tool])
        if route == "addresses":
            self.reset_lists()
            return self.list_data(ADDR, {"page": 1, "pageSize": 10})
        if route == "search":
            saved = self.addresses.get(text_arg(args, "address"))
            if not saved:
                raise Problem("session")
            self.address = saved
            self.outlets.clear()
            self.page.pop(SEARCH, None)
            self.page.pop(MENU, None)
            return self.list_data(SEARCH, {"query": text_arg(args, "query", 75), "addressId": saved})
        if route == "menu":
            rid = self.outlets.get(text_arg(args, "restaurant"))
            if not rid or not self.address:
                raise Problem("session")
            self.page.pop(MENU, None)
            return self.list_data(MENU, {"restaurantId": rid, "addressId": self.address, "page": 1})
        raise Problem("blocked")


class Handler(BaseHTTPRequestHandler):
    server_version = "CampusPlus"
    sys_version = ""

    def log_message(self, *args):
        # Do not log cookies, callback queries, search requests or response bodies.
        pass

    @property
    def config(self):
        return self.server.config

    @property
    def store(self):
        return self.server.sessions

    # ---- responses -------------------------------------------------------
    def send(self, status, data=b"", mime=MIME, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if self.config.secure:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if data and self.command != "HEAD":
            self.wfile.write(data)

    def reply(self, payload, status=200, extra=None):
        self.send(status, json.dumps(payload, allow_nan=False).encode("utf-8"), extra=extra)

    # ---- sessions --------------------------------------------------------
    def cookie_value(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
            return c[self.config.cookie_name].value
        except Exception:
            return None

    def set_cookie(self, sid):
        # Lax (not Strict) is required: Swiggy sends the browser back to
        # /oauth/callback from another site, and Strict would hide the cookie.
        value = f"{self.config.cookie_name}={sid}; Path=/; HttpOnly; SameSite=Lax"
        return value + ("; Secure" if self.config.secure else "")

    def current(self):
        sid = self.cookie_value()
        return sid, (self.store.get(sid) if sid else None)

    # ---- GET -------------------------------------------------------------
    def do_HEAD(self):
        if urlsplit(self.path).path == "/healthz":
            return self.send(200)
        self.send(404)

    def do_GET(self):
        if len(self.path) > 4096:
            return self.send(414)
        path = urlsplit(self.path)
        if path.path == "/healthz":
            # No Host check, no session: this is for Render's health checker.
            return self.reply({"status": "ok"})
        if not self.config.host_ok(self.headers.get("Host")):
            return self.send(403)
        if path.path == CALLBACK:
            return self.oauth_callback(path)
        if path.path == "/":
            sid, session = self.current()
            extra = {}
            if session is None:
                sid, session = self.store.create()
                extra["Set-Cookie"] = self.set_cookie(sid)
            page, mime = self.server.page, "text/html; charset=utf-8"
            if "gzip" in self.headers.get("Accept-Encoding", "").lower():
                page, extra["Content-Encoding"] = self.server.gzipped(), "gzip"
            extra["Vary"] = "Accept-Encoding, Cookie"
            return self.send(200, page, mime, extra)
        self.send(404)

    def oauth_callback(self, path):
        extra = {"Location": "/#swiggy"}
        sid, session = self.current()
        if session is None:
            # The sign-in did not start in this browser session, or it expired.
            sid, session = self.store.create()
            session.app.notice = "invalid_state"
            extra["Set-Cookie"] = self.set_cookie(sid)
            return self.send(303, extra=extra)
        app = session.app
        with app.lock:
            try:
                app.callback_result(parse_qs(path.query, keep_blank_values=True, max_num_fields=16))
            except Exception:
                app.notice = "sign_in"
            signed_in = bool(app.client and app.client.ready)
        if signed_in:
            # New session ID after sign-in, so an older ID can never be reused.
            new_sid, _ = self.store.rotate(sid)
            if new_sid:
                extra["Set-Cookie"] = self.set_cookie(new_sid)
        self.send(303, extra=extra)

    # ---- POST ------------------------------------------------------------
    def do_POST(self):
        if (not self.config.host_ok(self.headers.get("Host"))
                or self.headers.get("Origin") != self.config.origin
                or self.headers.get("X-CampusPlus") != "1"
                or self.headers.get_content_type() != "application/json"):
            return self.reply({"error": "session"}, 403)
        sid, session = self.current()
        if session is None:
            # Expired or missing. Hand out a fresh session so the next click works.
            sid, _ = self.store.create()
            return self.reply({"error": "session"}, 403, {"Set-Cookie": self.set_cookie(sid)})
        route = urlsplit(self.path).path
        if not route.startswith("/api/") or not ROUTE.fullmatch(route[5:]):
            return self.reply({"error": "blocked"}, 404)
        if not session.allow(self.server.clock()):
            return self.reply({"error": "rate", "retry": 30}, 429)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 1 <= n <= 4096:
                raise Problem("input")
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise Problem("input")
            with session.app.lock:
                result = session.app.action(route[5:], body)
            self.reply(result)
        except Problem as e:
            code = e.args[0]
            info = {"error": code}
            if code == "rate" and len(e.args) > 1:
                info["retry"] = e.args[1]
            if code == "format":
                detail = e.args[1] if len(e.args) > 1 else "RPC"
                # Only send fixed stage names, never Swiggy's raw response.
                if detail in ("RPC", "BODY", "ADDR-LIST", "ADDR-ID", "SEARCH-LIST", "MENU-LIST", "MENU-ID"):
                    info["detail"] = detail
            self.reply(info, 400)
        except (ValueError, TypeError, KeyError):
            self.reply({"error": "format"}, 400)
        except (ConnectionError, TimeoutError):
            return
        except Exception as e:
            note("api error: " + type(e).__name__)     # type only, never the message
            self.reply({"error": "service"}, 502)


class CampusServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, config, sessions=None, registry=None, clock=time.monotonic):
        super().__init__((config.bind, config.port), Handler)
        self.config, self.clock = config, clock
        self.registry = registry or ClientRegistry()
        self.sessions = sessions or SessionStore(
            lambda: App(self.config.origin, self.registry), config.idle_seconds,
            config.max_age_seconds, config.max_sessions, clock)
        self.page = (ROOT / "CampusPlus.html").read_bytes()
        self._gz, self._gz_lock = None, threading.Lock()

    def gzipped(self):
        """The page compressed once, the first time a browser asks for it."""
        with self._gz_lock:
            if self._gz is None:
                self._gz = gzip.compress(self.page, 6)
            return self._gz

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(20)
        return sock, addr

    def handle_error(self, request, client_address):
        # Never dump sensitive requests or Python error state into logs.
        pass


LocalServer = CampusServer   # name used by the original local-only version


def main():
    parser = argparse.ArgumentParser(description="Campus+ server (local or public)")
    parser.add_argument("--port", type=int, help="override PORT (default 8765 locally)")
    parser.add_argument("--host", help="override the bind address")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        config = cfg.from_env(port_override=args.port, bind_override=args.host)
        server = CampusServer(config)
    except cfg.ConfigError as e:
        print("Campus+ cannot start: " + str(e), file=sys.stderr)
        return 2
    except OSError:
        print("Campus+ could not start. The port is busy. Close the previous launcher and run it again.", file=sys.stderr)
        return 1
    stop = threading.Event()
    threading.Thread(target=lambda: [server.sessions.sweep() for _ in iter(lambda: stop.wait(60), True)],
                     daemon=True).start()
    print(f"\nCampus+ 1.1  /  The Last Mile Legends\nListening on {config.bind}:{config.port}\n"
          f"Public address: {config.base_url}\nSwiggy OAuth callback: {config.callback}\n"
          "Press Ctrl+C to stop.\n", file=sys.stderr, flush=True)
    local = config.base_url.startswith("http://")
    if local and not args.no_browser:
        threading.Timer(0.4, webbrowser.open, args=(config.base_url + "/",)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        for s in list(server.sessions.items.values()):
            if s.app.client:
                s.app.client.clear()
    return 0


if __name__ == "__main__":
    sys.exit(main())
