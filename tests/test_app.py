"""Integration checks. All remote replies are local fixtures.

Adapted from the single-user version: same three checks (sample flow, sign-in
callback and read-only flow, session protection), now against the per-browser
session server used for public hosting.
"""
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs, urlencode

from server import CALLBACK, Fixtures
from test_oauth import FakeSwiggy
from web_helpers import Site


class Provider(FakeSwiggy):
    def open(self, req, timeout):
        payload = json.loads(req.data)
        if payload.get('method') == 'tools/call':
            assert req.get_header('Authorization') == 'Bearer access-1'
            reply = Fixtures().post('/food', payload, {})
            if payload['params']['name'] == 'get_addresses':
                a = reply['result']['structuredContent']['addresses'][0]
                a['addressLine'] = 'private value'
                a['phoneNumber'] = '9876543210'
            return self.as_json(reply)
        return super().open(req, timeout)


class AppFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = Site()

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()

    def setUp(self):
        self.b = self.site.browser()
        self.assertEqual(self.b.get("/").status, 200)
        fake = patch("swiggy.build_opener", return_value=Provider())
        fake.start()
        self.addCleanup(fake.stop)

    def post(self, route, body, want=200):
        r = self.b.request("POST", "/api/" + route, body)
        self.assertEqual(self.b.header(r, 'Cache-Control'), ['no-store'])
        self.assertEqual(r.status, want, r.body)
        for private in (b'private value', b'9876543210', b'access-1', b'refresh-1', b'demo-gate'):
            self.assertNotIn(private, r.body)
        return r.json

    def test_sample(self):
        self.check_menu('sample', self.post('sample', {}))

    def test_callback_and_readonly_flow(self):
        u = self.post("connect", {"mode": "production"})['authorize']
        state = parse_qs(urlsplit(u).query)['state'][0]
        code = CALLBACK + '?' + urlencode({'code': 'test-login', 'state': state})
        r = self.b.get(code)
        self.assertEqual(r.status, 303)
        self.assertEqual(self.b.header(r, 'Location'), ['/#swiggy'])
        self.assertEqual(self.post('status', {})['connected'], True)
        self.check_menu('production', self.post('addresses', {'mode': 'production'}))

    def check_menu(self, mode, addresses):
        address = addresses['addresses'][0]['ref']
        with self.subTest("Requires a saved choice"):
            self.post("search", dict(mode=mode, address="arbitrary", query="veg"), 400)
        params = dict(mode=mode, address=address, query="butter chicken")
        matches = self.post("search", params)
        self.assertEqual(len(matches['restaurants']), 3)
        rid = matches["restaurants"][0]["ref"]
        self.assertEqual("demoKey" in matches["restaurants"][0], mode == 'sample')
        result = self.post("menu", dict(mode=mode, restaurant=rid))
        self.assertEqual(len(result['items']), 4)
        self.assertEqual(result['items'][2]['name'], 'Mini Veg Bowl')
        self.assertNotIn('id', result['items'][2])
        self.post("place_order", dict(mode=mode), 400)
        self.post("disconnect", {})
        self.assertFalse(self.post("status", {})["connected"])
        self.post("search", params, 400)

    def test_session_protection(self):
        for overrides in ({"Origin": "https://example.org"}, {"Cookie": ""}, {"X-CampusPlus": None}, {"Host": "wrong.example"}):
            self.assertEqual(self.b.request('POST', '/api/status', {}, overrides).status, 403)
        self.assertEqual(self.b.get("/server.py").status, 404)
        self.assertIn(b"Swiggy MCP", self.b.get("/").body)


if __name__ == "__main__":
    unittest.main()
