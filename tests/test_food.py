"""Offline tests for the compact Swiggy Food tool views."""

import json
import unittest
from food import normalize, next_params


class FoodViews(unittest.TestCase):
    def test_address_view_drops_contact_fields(self):
        payload = {"addresses": [
            {"id": "A", "addressTag": "Campus", "addressCategory": "OTHER",
             "addressLine": "Room 99, Hidden Road", "phoneNumber": "9000011111",
             "latitude": 42.12, "longitude": 41.32},
            {"id": "B", "addressCategory": "HOME", "locality": "Harirajpur"},
            {"id": "C", "addressTag": "Room 99", "addressLine": "Hidden Road"},
            {"id": "D", "addressTag": "+91 9000011111"},
        ], "resolution": {"defaultAddressId": "A"}}
        result = normalize("get_addresses", payload)
        self.assertEqual(result["addresses"][0], {"id": "A", "name": "Campus", "location": ""})
        self.assertEqual(result["addresses"][1], {"id": "B", "name": "HOME", "location": "Harirajpur"})
        for hidden in ("Room", "Road", "9000011111", "42.12", "41.32", "resolution"):
            self.assertNotIn(hidden, json.dumps(result))

    def test_restaurant_status_and_details(self):
        rows = [{"id": "first", "name": "Kitchen", "availabilityStatus": "OPEN",
                 "areaName": "Gate", "deliveryTimeRange": "32–35", "distanceKm": 5.4},
                {"id": "second", "name": "Cafe", "availabilityStatus": "UNAVAILABLE"},
                {"id": "third", "name": "Shop"}, {"name": "Missing ID"},
                {"id": "first", "name": "Duplicate"}]
        result = normalize("search_restaurants", {"restaurants": rows})["restaurants"]
        self.assertEqual([r["open"] for r in result], [True, False, None])
        self.assertEqual(result[0]["area"], "Gate · 5.4 km · 32–35 min")

    def test_menu_preserves_prices_and_unknowns(self):
        menu = {"categories": [
            {"title": "Meals", "subcategories": [
                {"title": "Rice", "items": [
                    {"id": "a", "name": "Bowl", "price": 185.5, "isVeg": False, "inStock": 1},
                    {"id": "b", "name": "Other", "inStock": 0},
                    {"id": "c", "name": "Bad", "price": float("nan"), "isVeg": "false"},
                    {"id": "d", "name": "Large", "price": 15000},
                ]}
            ]},
            {"title": "Offers", "items": [{"id": "a", "name": "Bowl"}]},
        ]}
        result = normalize("get_restaurant_menu", menu)["items"]
        self.assertEqual(result[0], {"id": "a", "name": "Bowl", "price": 185.5,
                                     "category": "Meals / Rice", "veg": False, "inStock": True})
        self.assertEqual([r["price"] for r in result], [185.5, None, None, 15000])
        self.assertIs(result[1]["inStock"], False)
        self.assertIsNone(result[2]["veg"])
        self.assertIsNone(result[2]["inStock"])
        menu["restaurant"] = {"isOpen": False}
        self.assertEqual(normalize("get_restaurant_menu", menu), {"items": []})

    def test_pagination(self):
        info = {"page": 3, "hasMore": True}
        self.assertEqual(next_params("get_addresses", {"pagination": info}), {"page": 4})
        self.assertEqual(next_params("get_restaurant_menu", info), {"page": 4})
        self.assertEqual(next_params("search_restaurants",
                                     {"hasMore": True, "nextOffset": "10"}), {"offset": 10})
        self.assertEqual(next_params("search_restaurants",
                                     {"hasMore": True, "nextOffset": "abc"}), {})
        self.assertEqual(next_params("get_restaurant_menu",
                                     {"hasMore": False, "page": 1}), {})

    def test_malformed_results(self):
        self.assertEqual(normalize("get_addresses", {"addresses": [False, None, {}]}), {"addresses": []})
        with self.assertRaises(ValueError):
            normalize("get_addresses", None)
        with self.assertRaises(ValueError):
            normalize("place_order", {})


if __name__ == "__main__":
    unittest.main()
