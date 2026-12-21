"""Offline checks for the documented Food response, older envelopes and errors."""

import json
import unittest
from unittest.mock import Mock
from server import App
from swiggy import Client, Problem, read_tool_data

LABEL = {"id": "private-account-id", "addressCategory": "University",
         "addressLine": "Hidden street", "phoneNumber": "9999999999"}
DATA = {"addresses": [LABEL], "pagination": {"page": 1, "hasMore": True, "total": 12},
        "resolution": {"resolutionSource": "ranked_saved_address", "defaultAddressId": LABEL["id"]}}


def block(text):
    return {"type": "text", "text": text}


class Results(unittest.TestCase):
    def test_direct_sw_food_result_precedes_summary(self):
        client = Client("production", "http://localhost:8765/oauth/callback", Mock())
        for summary in ["Found 12 saved addresses", json.dumps({"data": {"addresses": []}})]:
            client.rpc = Mock(return_value={"structuredContent": DATA, "content": [block(summary)]})
            self.assertEqual(client.tool("get_addresses", {}), DATA)

    def test_previous_envelope_supported(self):
        self.assertEqual(read_tool_data({"structuredContent": {"success": True, "data": DATA}}), DATA)

    def test_empty_structured_content_json_blocks(self):
        wrapper = {"success": True, "message": "ok", "pagination": DATA["pagination"],
                   "addresses": [], "data": {"addresses": [LABEL], "resolution": DATA["resolution"]}}
        for body in ({}, None):
            raw = {"structuredContent": body, "content": [block("Summary"), block(json.dumps(wrapper))]}
            self.assertEqual(read_tool_data(raw), DATA)

    def test_prose_never_interpreted_as_saved_address(self):
        with self.assertRaises(Problem) as caught:
            read_tool_data({"content": [block("1. [Home] Hidden street ...")]})
        self.assertEqual(caught.exception.args, ("format", "BODY"))

    def test_unsuccessful_reply_never_becomes_data(self):
        failed = {"success": False, "error": {"message": "Hidden street"}}
        for data in [{"isError": True, "structuredContent": DATA},
                     {"structuredContent": failed},
                     {"structuredContent": DATA, "content": [block(json.dumps(failed))]},
                     {"structuredContent": {"data": failed}}]:
            with self.assertRaises(Problem) as caught:
                read_tool_data(data)
            self.assertEqual(caught.exception.args, ("tool",))

    def test_retry_and_page_two(self):
        app = App(8765)
        app.client = Client("production", app.callback, Mock())
        app.client.ready = True
        app.client.rpc = Mock(side_effect=[
            {"structuredContent": {"odd": "Hidden street"}},
            {"structuredContent": DATA, "content": [block("Found 12 addresses")]},
            {"structuredContent": {"addresses": [{"id":"next_id", "addressTag":"XIM"}],
                                   "pagination":{"page":2,"hasMore":False,"total":12}}},
        ])
        with self.assertRaises(Problem) as caught:
            app.action("addresses", {"mode":"production"})
        self.assertEqual(caught.exception.args, ("format","ADDR-LIST"))
        result = app.action("addresses", {"mode":"production"})
        self.assertTrue(result["more"])
        self.assertEqual(result["addresses"][0]["name"], "University")
        for key in (LABEL["id"], LABEL["addressLine"], LABEL["phoneNumber"]):
            self.assertNotIn(key, json.dumps(result))
        result = app.action("more", {"mode":"production", "tool":"get_addresses"})
        self.assertEqual(app.client.rpc.call_args.args[1]["arguments"]["page"], 2)
        self.assertFalse(result["more"])
        self.assertEqual(result["addresses"][0]["name"], "XIM")

    def test_empty_pages_and_bad_identifiers_are_distinct(self):
        app = App(8765)
        app.client = Mock(mode="production", ready=True)
        for total in [0, None, 7]:
            app.client.tool.return_value = {"addresses": [], "pagination":{"total":total}}
            self.assertIs(app.action("addresses", {"mode":"production"})["noSavedAddresses"], total == 0)
        app.client.tool.return_value = {"addresses": [{"addressTag":"University"}]}
        with self.assertRaises(Problem) as caught:
            app.action("addresses", {"mode":"production"})
        self.assertEqual(caught.exception.args, ("format","ADDR-ID"))
