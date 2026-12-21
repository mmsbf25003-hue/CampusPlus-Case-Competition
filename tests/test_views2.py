"""Compatibility fixtures for the read-only field allowlist."""
import unittest

from food import normalize


class FieldAliases(unittest.TestCase):
    def test_address_aliases_preserve_id_and_strip_contact_data(self):
        rows = [
            {"address_id": "002", "address_tag": "Room 11", "address_category": "College",
             "phone_number": "1234567890", "address_line": "Unknown Street",
             "latitude": 20, "area_name": "Jatni"},
            {"addressId": 5, "label": "Campus", "name": "Private"},
            {"addressId": "002", "tag": "Duplicate"},
            {"id": 0, "addressId": "ignored", "tag": "9876543210", "name": "Private"},
            {"addressId": True, "addressTag": "Invalid ID"},
        ]
        self.assertEqual(normalize("get_addresses", {"addresses": rows})["addresses"], [
            {"id": "002", "name": "College", "location": "Jatni"},
            {"id": "5", "name": "Campus", "location": ""},
            {"id": "0", "name": "Saved address 4", "location": ""},
        ])

    def test_status_requires_an_explicit_value(self):
        rows = [
            {"restaurant_id": "a", "restaurant_name": "A", "availability_status": "open"},
            {"restaurantId": "b", "restaurantName": "B", "availabilityStatus": "CLOSED", "isOpen": True},
            {"restaurantId": "c", "name": "C", "availabilityStatus": "OPEN", "is_open": False},
            {"restaurantId": "d", "name": "D", "availabilityStatus": "UNKNOWN", "isOpen": True},
            {"restaurantId": "e", "name": "E"},
        ]
        got = normalize("search_restaurants", {"restaurants": rows})["restaurants"]
        self.assertEqual([row["id"] for row in got], list("abcde"))
        self.assertEqual([row["open"] for row in got], [True, False, False, None, None])

    def test_flat_and_nested_menu(self):
        item = {"item_id": "abc", "item_name": "Bowl", "is_veg": False, "in_stock": 0,
                "price": 180, "category": "Lunch"}
        expected = [{"id": "abc", "name": "Bowl", "veg": False, "inStock": False,
                     "price": 180, "category": "Lunch"}]
        for data in [{"items": [item]}, {"categories": [{"subCategories": [{"title": "Lunch",
                                                "menuItems": [item]}]}]}]:
            self.assertEqual(normalize("get_restaurant_menu", data)["items"], expected)
