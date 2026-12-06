"""Pure helper functions (no database): slot codes, distance, place matching, ranking.

Written by Humaira (auto-assign / host slots) and kept unchanged so her unit tests still apply.
"""
from __future__ import annotations

import math
import re
from typing import Any

NEARBY_KM = 3.0  # "around" the typed place: fallback slots must be this close


def floor_sort_key(floor: str) -> tuple[int, int | str]:
    value = floor.strip().upper()
    if value == "G":
        return (0, 0)
    if value.isdigit():
        return (1, int(value))
    return (2, value)


def clean_text(value: Any) -> Any:
    """Collapse whitespace; empty strings become None."""
    if isinstance(value, str):
        value = " ".join(value.split())
        return value or None
    return value


def slot_code_letter(area_name: str) -> str:
    """First ASCII letter of the area name (Dhanmondi -> D), or S."""
    return next((c for c in area_name.upper() if c.isascii() and c.isalpha()), "S")


def next_slot_code(area_name: str, existing_codes: list[str]) -> str:
    """Auto slot ID: first letter of the area + running number from 101 (D-101)."""
    letter = slot_code_letter(area_name)
    pattern = re.compile(rf"^{letter}-(\d+)$")
    numbers = [int(m.group(1)) for code in existing_codes if (m := pattern.match(code))]
    return f"{letter}-{max(numbers, default=100) + 1}"


def address_label(area: str, road_no: str | None, building: str | None) -> str:
    parts = [area]
    if road_no:
        parts.append(f"Road {road_no}")
    if building:
        parts.append(building)
    return " · ".join(parts)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in kilometres."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def floor_level(floor: str) -> int:
    """How many levels a floor is from the ground: G/0 -> 0, 2 -> 2, B2 -> 2."""
    value = (floor or "").strip().upper()
    if value in ("G", "GF", "GROUND", "0", ""):
        return 0
    if value.isdigit():
        return int(value)
    match = re.fullmatch(r"(?:B|LG|UG|L)-?(\d+)", value)
    if match:
        return int(match.group(1))
    digits = re.findall(r"\d+", value)
    return int(digits[0]) if digits else 99


def normalize_place(text: str) -> str:
    """Lower-case and collapse whitespace/punctuation: ' Dhanmondi,  Road 27 ' -> 'dhanmondi road 27'."""
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())


def match_areas(query: str, areas: list[dict]) -> list[dict]:
    """Areas whose name or address matches the typed location.

    1. The whole query appears in the name or address ("dhan" -> Dhanmondi).
    2. Otherwise any word of 3+ letters from the query appears in the name or
       address ("parking near gulshan" -> Gulshan).
    Each area needs: id, name, address.
    """
    q = normalize_place(query)
    if not q:
        return []

    def haystack(area: dict) -> str:
        return normalize_place(f"{area.get('name') or ''} {area.get('address') or ''}")

    exact = [a for a in areas if q in haystack(a)]
    if exact:
        return exact
    words = [w for w in q.split() if len(w) >= 3]
    return [a for a in areas if any(w in haystack(a) for w in words)]


def rank_candidates(candidates: list[dict], preferred_area_ids: set[int] | int,
                    origin: tuple[float, float] | None) -> list[dict]:
    """Order free slots nearest-first and annotate each with distance_km.

    Each candidate needs: id, code, area_id, floor, latitude, longitude.
    preferred_area_ids are the areas matching the driver's location.
    origin is the driver's (lat, lng), or the centre of the matched areas.
    """
    if isinstance(preferred_area_ids, int):
        preferred_area_ids = {preferred_area_ids}
    preferred = {int(i) for i in preferred_area_ids}
    ranked = []
    for slot in candidates:
        distance = None
        if origin and slot.get("latitude") is not None and slot.get("longitude") is not None:
            distance = haversine_km(origin[0], origin[1],
                                    float(slot["latitude"]), float(slot["longitude"]))
        ranked.append({**slot, "distance_km": None if distance is None else round(distance, 2),
                       "floor_level": floor_level(slot["floor"]),
                       "in_location": int(slot["area_id"]) in preferred})
    ranked.sort(key=lambda s: (
        not s["in_location"],
        s["distance_km"] is None,
        s["distance_km"] if s["distance_km"] is not None else 0.0,
        s["floor_level"],
        s["code"],
    ))
    return ranked


def within_reach(ranked: list[dict], radius_km: float = NEARBY_KM) -> list[dict]:
    """Keep slots in the typed place plus those within radius_km around it."""
    return [s for s in ranked if s["in_location"]
            or (s["distance_km"] is not None and s["distance_km"] <= radius_km)]
