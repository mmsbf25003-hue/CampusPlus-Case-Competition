"""Offline OAuth and MCP contract tests. All network I/O uses a fake opener."""
import base64
import hashlib
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from swiggy import Client, HTTPS, Problem


CALLBACK = "http://localhost:8912/oauth/callback"
READS = ("get_addresses", "search_restaurants", "get_restaurant_menu")


class FakeSwiggy:
    """Stand in for urllib's opener so the normal HTTP encoding/error path runs."""

    def __init__(self):
        self.sent = []
        self.errors = []
        self.protocol = "2025-06-18"
        self.visible = READS
        self.token_no = 0

    def open(self, req, timeout):
        payload = json.loads(req.data)
        url = urlsplit(req.full_url)
        assert url.scheme == "https" and url.netloc == "mcp.swiggy.com"
        assert req.method == "POST"
        assert req.get_header("Content-type") == "application/json"
        headers = {k.lower(): v for k, v in req.header_items()}
        event = payload.get("method", url.path)
        self.sent.append((event, payload, headers))
        if self.errors:
            code = self.errors.pop(0)
            if code > 0:
                raise HTTPError(req.full_url, code, "mock", {"Retry-After": "17"}, io.BytesIO())
            return self.as_json({"jsonrpc": "2.0", "id": payload["id"], "error": {"code": code}})
        if url.path == "/auth/register":
            return self.as_json({"client_id": "campus-test"})
        if url.path == "/auth/token":
            self.token_no += 1
            return self.as_json({"access_token": f"access-{self.token_no}",
                                 "refresh_token": f"refresh-{self.token_no}", "expires_in": 900})
        assert url.path == "/food" and payload["jsonrpc"] == "2.0"
        if event == "initialize":
            result = {"protocolVersion": self.protocol, "capabilities": {"tools": {}}}
        elif event == "notifications/initialized":
            assert "id" not in payload
            return io.BytesIO()
        elif event == "tools/list":
            if not payload["params"].get("cursor"):
                result = {"tools": [{"name": self.visible[0]}], "nextCursor": "second"}
            else:
                assert payload["params"]["cursor"] == "second"
                result = {"tools": [{"name": t} for t in self.visible[1:]]}
        elif event == "tools/call":
            assert payload["params"]["name"] in READS
            result = {"isError": False, "structuredContent": {"success": True, "data": {"ok": True}}}
        else:
            raise AssertionError(event)
        return self.as_json({"jsonrpc": "2.0", "id": payload["id"], "result": result})

    @staticmethod
    def as_json(value):
        return io.BytesIO(json.dumps(value).encode("utf-8"))


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSwiggy()
        with patch("swiggy.build_opener", return_value=self.fake):
            transport = HTTPS("production")
        self.client = Client("production", CALLBACK, transport)
        clock = patch("swiggy.time.monotonic", return_value=1000)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def start(self):
        url = urlsplit(self.client.begin())
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", "mcp.swiggy.com", "/auth/authorize"))
        return {k: v[0] for k, v in parse_qs(url.query).items()}

    def login(self):
        self.client.finish(self.start()["state"], "example-code")

    def problem(self, expected, fn, *args):
        with self.assertRaises(Problem) as caught:
            fn(*args)
        self.assertEqual(caught.exception.args[0], expected)
        return caught.exception.args

    def test_public_registration_pkce_and_handshake(self):
        query = self.start()
        self.assertEqual(query["scope"], "mcp:tools")
        self.assertEqual(query["client_id"], "campus-test")
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["redirect_uri"], CALLBACK)
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertNotIn("code_verifier", query)
        self.client.finish(query["state"], "test-code")
        self.assertTrue(self.client.ready)
        self.assertEqual([s[0] for s in self.fake.sent], [
            "/auth/register", "/auth/token", "initialize", "notifications/initialized",
            "tools/list", "tools/list",
        ])
        registration = self.fake.sent[0][1]
        self.assertEqual(registration["redirect_uris"], [CALLBACK])
        self.assertEqual(registration["token_endpoint_auth_method"], "none")
        self.assertEqual(registration["scope"], "mcp:tools")
        exchange = self.fake.sent[1][1]
        self.assertEqual(exchange["code"], "test-code")
        self.assertEqual(exchange["grant_type"], "authorization_code")
        self.assertEqual(exchange["redirect_uri"], CALLBACK)
        verifier = exchange["code_verifier"]
        self.assertRegex(verifier, r"^[A-Za-z0-9._~-]{43,128}$")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        self.assertEqual(query["code_challenge"], challenge)
        for name in READS:
            self.assertEqual(self.client.tool(name, {}), {"ok": True})
        for event, _, headers in self.fake.sent[2:]:
            self.assertEqual(headers["authorization"], "Bearer access-1")
            self.assertIn("text/event-stream", headers["accept"])
            if event != "initialize":
                self.assertEqual(headers["mcp-protocol-version"], self.fake.protocol)

    def test_state_superseded_mismatched_and_replayed(self):
        old, new = self.start(), self.start()
        self.assertNotEqual(old["state"], new["state"])
        self.assertNotEqual(old["code_challenge"], new["code_challenge"])
        for state in ("", "other", old["state"]):
            self.problem("invalid_state", self.client.finish, state, "code")
        self.assertEqual(len(self.fake.sent), 1)
        self.client.finish(new["state"], "code")
        self.problem("invalid_state", self.client.finish, new["state"], "code")
        self.assertEqual(self.fake.token_no, 1)

    def test_denial_and_expired_state_do_not_exchange_tokens(self):
        state = self.start()["state"]
        self.problem("denied", self.client.finish, state, None, True)
        self.problem("invalid_state", self.client.finish, state, "code")
        state = self.start()["state"]
        self.clock.return_value += 601
        self.problem("sign_in", self.client.finish, state, "code")
        self.assertEqual(len(self.fake.sent), 1)

    def test_read_only_and_no_call_before_handshake(self):
        self.problem("blocked", self.client.tool, "get_addresses", {})
        self.login()
        count = len(self.fake.sent)
        for tool in ("place_order", "update_food_cart", "cancel_order", "delete_address"):
            self.problem("blocked", self.client.tool, tool, {})
            self.problem("blocked", self.client.rpc, "tools/call", {"name": tool, "arguments": {}})
        self.problem("blocked", self.client.rpc, "unknown", {})
        self.assertEqual(len(self.fake.sent), count)

    def test_missing_tool_or_unknown_protocol_clears_session(self):
        self.fake.visible = READS[:2]
        self.problem("permissions", self.login)
        self.assertFalse(self.client.ready)
        self.assertIsNone(self.client.token)
        self.fake.protocol = "unknown"
        self.problem("protocol", self.login)
        self.assertFalse(self.client.ready)
        self.assertIsNone(self.client.token)

    def test_expiry_refresh_and_rotating_tokens(self):
        self.login()
        self.clock.return_value += 841
        self.client.tool("get_addresses", {})
        self.assertEqual(self.fake.sent[-2][1], {"grant_type": "refresh_token",
                                                "refresh_token": "refresh-1"})
        self.assertEqual(self.fake.sent[-1][2]["authorization"], "Bearer access-2")
        self.assertEqual(self.client.refresh_token, "refresh-2")

    def test_http_or_rpc_auth_failure_is_retried_once(self):
        self.login()
        for i, code in enumerate([401, -32001], start=1):
            self.fake.errors = [code]
            self.assertTrue(self.client.tool("get_addresses", {})["ok"])
            self.assertEqual([s[0] for s in self.fake.sent[-3:]],
                             ["tools/call", "/auth/token", "tools/call"])
            self.assertEqual(self.fake.sent[-2][1]["refresh_token"], f"refresh-{i}")
            self.assertEqual(self.fake.sent[-1][2]["authorization"], f"Bearer access-{i+1}")

    def test_failed_refresh_or_revocation_requires_new_login(self):
        self.login()
        self.fake.errors = [401, 400]
        self.problem("sign_in", self.client.tool, "get_addresses", {})
        self.assertIsNone(self.client.token)
        self.login()
        self.fake.errors = [419]
        self.problem("sign_in", self.client.tool, "get_addresses", {})
        self.assertFalse(self.client.ready)
        self.assertIsNone(self.client.refresh_token)

    def test_access_denials_and_rate_backoff(self):
        self.fake.errors = [400]
        self.problem("access", self.client.begin)
        self.login()
        for code in (403, -32003):
            self.fake.errors = [code]
            self.problem("access", self.client.tool, "get_addresses", {})
        self.fake.errors = [429]
        args = self.problem("rate", self.client.tool, "get_addresses", {})
        self.assertEqual(args, ("rate", 17))
        count = len(self.fake.sent)
        self.problem("rate", self.client.tool, "get_addresses", {})
        self.assertEqual(len(self.fake.sent), count)
        self.clock.return_value += 18
        self.assertTrue(self.client.tool("get_addresses", {})["ok"])


if __name__ == "__main__":
    unittest.main()
