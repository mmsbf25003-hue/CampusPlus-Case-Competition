"""Privacy-limited views of Swiggy Food MCP results.

Reference: https://mcp.swiggy.com/builders/docs/reference/food/
Check the tool result before calling normalize. This module never
reads address lines, phone numbers, exact coordinates or order data. The UI
must treat returned strings as plain text, and wait for a user choice.
"""

from __future__ import annotations

import math
import re
import unicodedata
from itertools import islice


def _label(value, limit=100):
    if not isinstance(value, str):
        return ""
    clean = "".join(
        ch for ch in value if unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}
    )
    return " ".join(clean.split())[:limit]


def _short_tag(value):
    """Avoid echoing a street address, room number, phone, email or URL."""
    tag = _label(value)
    if not tag or len(tag) > 36 or len(tag.split()) > 4:
        return ""
    if not all(ch.isalpha() or unicodedata.category(ch).startswith("M")
               or ch in " -’'" for ch in tag):
        return ""
    if re.search(r"(?i)\b(house|flat|block|road|street|apartment|lane|floor|room|plot|sector)\b", tag):
        return ""
    return tag if any(ch.isalpha() for ch in tag) else ""


def _id(raw):
    # Treat IDs as opaque. Do not normalize whitespace, truncate, or create IDs.
    if type(raw) is int and raw >= 0:
        return str(raw)
    if (isinstance(raw, str) and raw.strip() and len(raw) <= 512
            and not any(unicodedata.category(c) in {"Cc", "Cs"} for c in raw)):
        return raw
    return ""


def _field(row, *keys):
    """Recognise explicit aliases only. Keep false, 0 and empty lists intact."""
    return next((row[key] for key in keys if row.get(key) not in (None, "")), None)


def _row_id(row, *aliases):
    return _id(row.get("id")) or _id(_field(row, *aliases))


def _tag(row, *keys):
    for key in keys:
        value = _short_tag(row.get(key))
        if value:
            return value
    return ""


def _flag(raw):
    if isinstance(raw, bool):
        return raw
    if type(raw) in (int, float) and raw in (0, 1):
        return bool(raw)
    return None


def _is_open(row):
    status = _label(_field(row, "availabilityStatus", "availability_status")).upper()
    flag = _flag(_field(row, "isOpen", "is_open"))
    if status in {"CLOSED", "UNAVAILABLE"} or flag is False:
        return False
    return True if status == "OPEN" else None


def _number(raw):
    # Swiggy Food documents numeric item prices. Never divide a large value
    # by 100 based on its size, or treat a missing field as a free item.
    if type(raw) not in (int, float):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _rows(value):
    if isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _unique(rows):
    seen = set()
    for row in rows:
        key = row["id"]
        if key and key not in seen:
            seen.add(key)
            yield row


def _addresses(data):
    for i, address in enumerate(_rows(data.get("addresses")), 1):
        name = (_tag(address, "addressTag", "address_tag", "tag", "addressLabel",
                     "address_label", "label", "addressCategory", "address_category",
                     "category", "addressType", "address_type")
                or f"Saved address {i}")
        # Most real responses have no separate locality field. Never infer one
        # from addressLine, including when it is the only human-readable field.
        area = _tag(address, "locality", "areaName", "area_name")
        key = _row_id(address, "addressId", "address_id", "addressID", "savedAddressId",
                      "saved_address_id")
        yield {"id": key, "name": name, "location": area}


def _restaurants(data):
    for restaurant in _rows(data.get("restaurants")):
        name = _label(_field(restaurant, "name", "restaurantName", "restaurant_name"))
        if not name:
            continue
        distance = _number(_field(restaurant, "distanceKm", "distance_km"))
        minutes = _number(_field(restaurant, "deliveryTimeMinutes", "delivery_time_minutes"))
        eta = _label(_field(restaurant, "deliveryTimeRange", "delivery_time_range"), 45)
        if eta and re.fullmatch(r"[\d\s–—-]+", eta):
            eta += " min"
        if not eta and minutes is not None:
            eta = f"{minutes:g} min"
        details = [
            _label(_field(restaurant, "areaName", "area_name"), 65),
            f"{distance:g} km" if distance is not None else "",
            eta,
        ]
        yield {
            "id": _row_id(restaurant, "restaurantId", "restaurant_id", "restaurantID"),
            "name": name,
            "area": " · ".join(filter(None, details)),
            "open": _is_open(restaurant),
        }


def _dishes(categories, names=(), depth=0):
    # Category pages can contain both plain and nested entries.
    for node in _rows(categories):
        title = _label(_field(node, "title", "name", "categoryName", "category_name"), 80)
        path = names + ((title,) if title else ())
        for item in _rows(_field(node, "items", "dishes", "menuItems", "menu_items")):
            name = _label(_field(item, "name", "itemName", "item_name", "dishName", "dish_name"))
            if not name:
                continue
            yield {
                "id": _row_id(item, "itemId", "item_id", "menuItemId", "menu_item_id",
                              "dishId", "dish_id"),
                "name": name,
                "price": _number(item.get("price")),
                "veg": _flag(_field(item, "isVeg", "is_veg")),
                "inStock": _flag(_field(item, "inStock", "in_stock")),
                "category": " / ".join(path) or _label(item.get("category"), 80),
            }
        if depth < 6:
            # Stop on deeply nested or malformed trees, including empty titles.
            children = _field(node, "subcategories", "subCategories", "sub_categories")
            yield from _dishes(children, path, depth + 1)


def normalize(tool_name: str, data: dict) -> dict:
    """Select only the fields needed for a single read-only page."""
    if not isinstance(data, dict):
        raise ValueError("Expected a Swiggy Food data object.")
    if tool_name == "get_addresses":
        return {"addresses": list(_unique(_addresses(data)))}
    if tool_name == "search_restaurants":
        return {"restaurants": list(_unique(_restaurants(data)))}
    if tool_name == "get_restaurant_menu":
        restaurant = data.get("restaurant")
        if isinstance(restaurant, dict) and _is_open(restaurant) is False:
            return {"items": []}
        categories = data.get("categories", [data])
        return {"items": list(islice(_unique(_dishes(categories)), 400))}
    raise ValueError("Unsupported Food tool.")


def next_params(tool_name: str, data: dict) -> dict:
    """Return only the next-page arguments, or {}. Keep query and ID unchanged."""
    if not isinstance(data, dict):
        return {}
    if tool_name == "search_restaurants":
        if data.get("hasMore") is not True:
            return {}
        offset = data.get("nextOffset")
        if isinstance(offset, str) and re.fullmatch(r"[0-9]{1,15}", offset):
            offset = int(offset)
        # The output permits strings, but the input type requires a number.
        return {"offset": offset} if type(offset) is int and offset > 0 else {}
    if tool_name == "get_addresses":
        page_info = data.get("pagination")
    elif tool_name == "get_restaurant_menu":
        page_info = data
    else:
        return {}
    if not isinstance(page_info, dict) or page_info.get("hasMore") is not True:
        return {}
    page = page_info.get("page")
    return {"page": page + 1} if type(page) is int and page > 0 else {}
