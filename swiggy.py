"""Swiggy Food MCP. A read-only client for one local Campus+ session.

Implements the published stateless JSON transport with Python's standard library.
The client talks to three tools only. Nothing is sent to an LLM.
"""
from __future__ import annotations

import base64
import hashlib
import itertools
import json
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASES = {"production": "https://mcp.swiggy.com", "staging": "https://mcp-staging.swiggy.com"}
TOOLS = frozenset({"get_addresses", "search_restaurants", "get_restaurant_menu"})
PROTOCOLS = ("2025-06-18", "2025-11-25", "2025-03-26", "2024-11-05")
APP = {"name": "campusplus-xim", "version": "1.1.0"}


class Problem(Exception):
    """Only a short public code is returned to the browser."""


def read_tool_data(out):
    """Read a Food result without treating its natural-language summary as data.

    https://mcp.swiggy.com/builders/docs/build/read-tool-results/
    Direct structuredContent is preferred. Accept the older wrapped format
    too. Never return an upstream error message, which may contain user data.
    """
    if not isinstance(out, dict):
        raise Problem("format", "BODY")
    if out.get("isError"):
        raise Problem("tool")
    structured = out.get("structuredContent")
    blocks = out.get("content")
    envelope = None
    if isinstance(blocks, list):
        for block in blocks:
            if not isinstance(block, dict) or block.get("type", "text") != "text":
                continue
            text = block.get("text")
            if isinstance(text, str) and text.lstrip().startswith("{"):
                try:
                    envelope = json.loads(text)
                except (ValueError, RecursionError):
                    continue
                break

    # A protocol-level success can still contain a tool-level failure.
    for candidate in (structured, envelope):
        if isinstance(candidate, dict) and (candidate.get("success") is False
                                           or candidate.get("isError") is True):
            raise Problem("tool")
    value = structured or envelope
    if not isinstance(value, dict) or not value:
        raise Problem("format", "BODY")
    fields = {k: v for k, v in value.items() if k not in ("success", "message", "data")}
    nested = value.get("data")
    if isinstance(nested, dict):
        if nested.get("success") is False or nested.get("isError") is True:
            raise Problem("tool")
        fields.update(nested)
    if not fields:
        raise Problem("format", "BODY")
    return fields


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Do not forward a token or the authorization code across origins.
        return None


class HTTPS:
    def __init__(self, environment):
        self.base = BASES[environment]
        self.opener = build_opener(NoRedirect())

    def post(self, path, payload, headers=None):
        if path not in ("/food", "/auth/register", "/auth/token"):
            raise Problem("blocked")
        h = {"Content-Type": "application/json", "Accept": "application/json",
             "User-Agent": "CampusPlus-XIM/1.1"}
        h.update(headers or {})
        req = Request(self.base + path, json.dumps(payload).encode(), h, method="POST")
        try:
            with self.opener.open(req, timeout=16) as response:
                raw = response.read(4_194_305)
            if len(raw) > 4_194_304:
                raise Problem("format")
            if not raw.strip():
                return {}
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise Problem("format")
            return body
        except HTTPError as err:
            err.close()
            if err.code == 429:
                try:
                    retry = min(86400, max(1, int(err.headers.get("Retry-After", "60"))))
                except ValueError:
                    retry = 60
                raise Problem("rate", retry) from None
            if err.code in (401, 419):
                raise Problem("revoked" if err.code == 419 else "unauthorized") from None
            if err.code == 403 or (path == "/auth/register" and 400 <= err.code < 500):
                raise Problem("access") from None
            if path == "/auth/token":
                raise Problem("sign_in") from None
            raise Problem("service") from None
        except (ValueError, UnicodeError):
            raise Problem("format") from None
        except (OSError, URLError, TimeoutError):
            raise Problem("network") from None


def safe_str(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) < 32768


class Client:
    def __init__(self, environment, callback, transport=None):
        self.mode = environment
        self.callback = callback
        self.io = transport if transport is not None else HTTPS(environment)
        self.calls = itertools.count(1)
        self.client_id = None
        self.wait_until = 0.0
        self.clear()

    def clear(self):
        self.login = None
        self.token = self.refresh_token = self.version = None
        self.expiry = 0
        self.ready = False

    def _post(self, *args):
        if time.monotonic() < self.wait_until:
            raise Problem("rate", int(self.wait_until - time.monotonic()) + 1)
        try:
            return self.io.post(*args)
        except Problem as exc:
            if exc.args[0] == "rate":
                self.wait_until = time.monotonic() + exc.args[1]
            raise

    def begin(self):
        if self.mode not in BASES:
            raise Problem("blocked")
        self.clear()
        if not self.client_id:
            reply = self._post("/auth/register", {
                "client_name": "Campus+ | The Last Mile Legends",
                "redirect_uris": [self.callback],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "scope": "mcp:tools",
            })
            if not safe_str(reply.get("client_id")):
                raise Problem("access")
            self.client_id = reply["client_id"]
        verifier = secrets.token_urlsafe(56)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        state = secrets.token_urlsafe(32)
        self.login = (state, verifier, time.monotonic() + 600)
        return BASES[self.mode] + "/auth/authorize?" + urlencode({
            "client_id": self.client_id, "response_type": "code", "redirect_uri": self.callback,
            "code_challenge": challenge, "code_challenge_method": "S256", "scope": "mcp:tools", "state": state,
        })

    def finish(self, state, code, denied=False):
        if not self.login or not safe_str(state) or not secrets.compare_digest(self.login[0].encode(), state.encode()):
            raise Problem("invalid_state")
        _, verifier, deadline = self.login
        self.login = None
        if denied:
            raise Problem("denied")
        if time.monotonic() > deadline or not safe_str(code):
            raise Problem("sign_in")
        self._tokens({"grant_type": "authorization_code", "code": code,
                      "code_verifier": verifier, "redirect_uri": self.callback})
        self.initialize()

    def _tokens(self, request):
        body = self._post("/auth/token", request)
        access = body.get("access_token")
        try:
            duration = int(body.get("expires_in", 3600))
        except (TypeError, ValueError, OverflowError):
            duration = 0
        if not safe_str(access) or not access.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in access) or duration < 1:
            self.clear()
            raise Problem("sign_in")
        self.token = access
        self.refresh_token = body.get("refresh_token")
        self.expiry = time.monotonic() + duration

    def _refresh(self):
        if not safe_str(self.refresh_token):
            self.clear()
            raise Problem("sign_in")
        try:
            self._tokens({"grant_type": "refresh_token", "refresh_token": self.refresh_token})
        except Problem as exc:
            if exc.args[0] not in ("network", "rate"):
                self.clear()
            raise

    def get_swiggy_access_token(self):
        if not self.token:
            raise Problem("sign_in")
        if time.monotonic() >= self.expiry - 60:
            self._refresh()
        return self.token

    def initialize(self):
        try:
            init = self.rpc("initialize", {"protocolVersion": PROTOCOLS[0], "capabilities": {}, "clientInfo": APP})
            self.version = init.get("protocolVersion")
            if self.version not in PROTOCOLS:
                raise Problem("protocol")
            self.rpc("notifications/initialized", {})
            names, page = set(), {}
            for _ in range(8):
                result = self.rpc("tools/list", page)
                tools = result.get("tools")
                if not isinstance(tools, list):
                    raise Problem("format")
                names.update(t.get("name") for t in tools if isinstance(t, dict) and safe_str(t.get("name")))
                if TOOLS <= names or not result.get("nextCursor"):
                    break
                page = {"cursor": result["nextCursor"]}
            if not TOOLS <= names:
                raise Problem("permissions")
            self.ready = True
        except Exception:
            self.clear()
            raise

    def rpc(self, method, params):
        if method not in ("initialize", "notifications/initialized", "tools/list", "tools/call"):
            raise Problem("blocked")
        if method == "tools/call" and (not self.ready or params.get("name") not in TOOLS):
            raise Problem("blocked")
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        if not method.startswith("notifications/"):
            packet["id"] = next(self.calls)
        for attempt in range(2):
            headers = {"Accept": "application/json, text/event-stream"}
            if self.mode != "sample":
                headers["Authorization"] = "Bearer " + self.get_swiggy_access_token()
            if self.version:
                headers["MCP-Protocol-Version"] = self.version
            try:
                body = self._post("/food", packet, headers)
                if isinstance(body.get("error"), dict):
                    value = body["error"].get("code")
                    if value == -32000:
                        self.wait_until = time.monotonic() + 60
                        raise Problem("rate", 60)
                    raise Problem({-32001: "unauthorized", -32003: "access"}.get(value, "rpc"))
                if "id" not in packet:
                    return {}
                if body.get("jsonrpc") != "2.0" or body.get("id") != packet["id"] or not isinstance(body.get("result"), dict):
                    raise Problem("format")
                return body["result"]
            except Problem as exc:
                if exc.args[0] == "unauthorized" and not attempt and self.mode != "sample":
                    self._refresh()
                    continue
                if exc.args[0] in ("revoked", "unauthorized"):
                    self.clear()
                    raise Problem("sign_in") from None
                raise
        raise Problem("service")

    def tool(self, name, args):
        if name not in TOOLS:
            raise Problem("blocked")
        out = self.rpc("tools/call", {"name": name, "arguments": args})
        return read_tool_data(out)
