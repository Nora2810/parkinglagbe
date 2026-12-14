"""Humaira Fairuj (23201567) · Member 2: places and maps, shared by Member 2's features
(slot administration, auto-assignment, analytics).

    The built-in list of Dhaka areas (DHAKA_PLACES), place-name matching and
    distances (haversine_km), and OpenStreetMap Nominatim look-ups: search,
    reverse geocoding (what is at this map point) and area positions.

    Parking areas are geocoded with the OpenStreetMap Nominatim API (locate_place):
    when an area is created, in the background at start-up for older areas, and
    when the host presses "Find on map" on the slot form. Nominatim's usage policy
    is kept: one request a second, a User-Agent naming the app, answers cached in
    geocode_cache. Without internet the built-in Dhaka list is used. The map is
    drawn with Leaflet and OpenStreetMap tiles. Times use Dhaka time (UTC+6).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time as clock
from datetime import timedelta
from typing import Any

import httpx

from backend.app.database import get_db, utcnow

logger = logging.getLogger(__name__)


NEARBY_KM = 3.0  # "around" the typed place: fallback slots must be this close

# Built-in list of Dhaka areas with the approximate centre point of each
# (latitude, longitude), read off a map. When a host types one of these as a
# slot's area, the area gets these coordinates automatically, so distances can
# be calculated without the host entering any numbers. Areas not in the list
# are still saved; they just have no coordinates until the map pin arrives.
DHAKA_PLACES: dict[str, tuple[float, float]] = {
    "Agargaon": (23.7780, 90.3780),
    "Azimpur": (23.7270, 90.3860),
    "Badda": (23.7800, 90.4260),
    "Banani": (23.7937, 90.4043),
    "Banglamotor": (23.7460, 90.3940),
    "Baridhara": (23.8000, 90.4210),
    "Bashabo": (23.7400, 90.4300),
    "Bashundhara": (23.8190, 90.4520),
    "Dhanmondi": (23.7461, 90.3742),
    "Elephant Road": (23.7390, 90.3880),
    "Farmgate": (23.7577, 90.3897),
    "Gabtoli": (23.7830, 90.3440),
    "Gulshan": (23.7925, 90.4078),
    "Gulshan 1": (23.7806, 90.4163),
    "Gulshan 2": (23.7949, 90.4143),
    "Hazaribagh": (23.7350, 90.3700),
    "Jatrabari": (23.7100, 90.4350),
    "Kalabagan": (23.7495, 90.3835),
    "Karwan Bazar": (23.7507, 90.3933),
    "Khilgaon": (23.7510, 90.4290),
    "Khilkhet": (23.8290, 90.4220),
    "Lalmatia": (23.7560, 90.3685),
    "Malibagh": (23.7480, 90.4180),
    "Mirpur": (23.8223, 90.3654),
    "Mirpur 10": (23.8069, 90.3687),
    "Moghbazar": (23.7490, 90.4060),
    "Mohakhali": (23.7780, 90.4000),
    # Town Hall / bus stand, the part people mean by "Mohammadpur" (the old
    # point at Krishi Market made Town Hall look nearer to Lalmatia).
    "Mohammadpur": (23.7605, 90.3630),
    "Motijheel": (23.7330, 90.4172),
    "New Market": (23.7333, 90.3850),
    "Old Dhaka": (23.7100, 90.4070),
    "Paltan": (23.7365, 90.4130),
    "Panthapath": (23.7516, 90.3870),
    "Rampura": (23.7610, 90.4210),
    "Shahbagh": (23.7389, 90.3958),
    "Shantinagar": (23.7390, 90.4150),
    "Shyamoli": (23.7740, 90.3650),
    "Tejgaon": (23.7639, 90.3925),
    "Uttara": (23.8759, 90.3795),
    "Wari": (23.7180, 90.4190),
}
# Other spellings people commonly type -> the name used in DHAKA_PLACES.
DHAKA_ALIASES: dict[str, str] = {
    "dhanmondi 27": "Dhanmondi", "kawran bazar": "Karwan Bazar", "kawran bazaar": "Karwan Bazar",
    "karwan bazaar": "Karwan Bazar", "mohammedpur": "Mohammadpur", "mogbazar": "Moghbazar",
    "maghbazar": "Moghbazar", "puran dhaka": "Old Dhaka", "sadarghat": "Old Dhaka",
    "bashundhara r a": "Bashundhara", "motijhil": "Motijheel", "shahbag": "Shahbagh",
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in kilometres."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def normalize_place(text: str) -> str:
    """Lower-case and collapse whitespace/punctuation: ' Dhanmondi,  Road 27 ' -> 'dhanmondi road 27'."""
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())


def known_place(name: str) -> tuple[str, float, float] | None:
    """Look a typed area up in the built-in Dhaka list.

    Returns (list name, latitude, longitude) or None. Tries, in order:
    the exact name ("banani" -> Banani), a known other spelling
    ("kawran bazar" -> Karwan Bazar), then the longest list name that appears
    as whole words in the text ("Banani Road 11" -> Banani,
    "Gulshan 2 Circle" -> Gulshan 2).
    """
    text = normalize_place(name)
    if not text:
        return None
    by_key = {normalize_place(k): k for k in DHAKA_PLACES}
    by_key.update({normalize_place(a): k for a, k in DHAKA_ALIASES.items()})
    if text in by_key:
        key = by_key[text]
    else:
        padded = f" {text} "
        hits = [k for k in by_key if f" {k} " in padded]
        if not hits:
            return None
        key = by_key[max(hits, key=len)]
    lat, lng = DHAKA_PLACES[key]
    return key, lat, lng


# ---------------------------------------------------------------------------
# OpenStreetMap (Nominatim) look-ups
# ---------------------------------------------------------------------------
# Locations: parking areas are geocoded with the OpenStreetMap Nominatim API
# (https://nominatim.org). Nominatim's usage policy is followed: at most one
# request a second, a User-Agent naming the app, answers cached in
# geocode_cache, and no look-ups while the user is still typing. When the API
# cannot be reached, the built-in Dhaka list is used instead.

NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org").rstrip("/")
GEOCODING_ON = os.getenv("GEOCODING", "nominatim").strip().lower() not in {"off", "none", "0", "false"}
GEOCODER_USER_AGENT = "ParkingLagbe/0.1 (CSE471 student project)"
DHAKA_CENTRE = (23.7806, 90.4070)
DHAKA_RADIUS_KM = 60.0          # results further away are not "in Dhaka" and are ignored
LIST_MATCH_KM = 5.0             # an OSM result must be this close to the Dhaka-list point
NOT_FOUND_RETRY = timedelta(days=7)

_geo_lock = threading.Lock()
_geo_last_call = 0.0


class GeocodingUnavailable(Exception):
    """Nominatim could not be reached (no internet, timeout, error status)."""


def _nominatim(path: str, params: dict) -> Any:
    """One call to the Nominatim API, at most one per second across the server."""
    global _geo_last_call
    if not GEOCODING_ON:
        raise GeocodingUnavailable("Geocoding is turned off (GEOCODING=off).")
    with _geo_lock:
        for attempt in (1, 2):  # one retry when the connection is slow or drops
            wait = _geo_last_call + 1.1 - clock.monotonic()
            if wait > 0:
                clock.sleep(wait)
            try:
                response = httpx.get(f"{NOMINATIM_URL}/{path}",
                                     params={**params, "format": "jsonv2", "accept-language": "en"},
                                     headers={"User-Agent": GEOCODER_USER_AGENT}, timeout=10.0)
                response.raise_for_status()
                return response.json()
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                if attempt == 2:
                    logger.warning("Nominatim %s failed: %s", path, exc)
                    raise GeocodingUnavailable(str(exc)) from exc
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Nominatim %s failed: %s", path, exc)
                raise GeocodingUnavailable(str(exc)) from exc
            finally:
                _geo_last_call = clock.monotonic()


def _cache_get(key: str) -> dict | None:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT latitude, longitude, label, found, looked_up_at
                          FROM geocode_cache WHERE cache_key = %s""", (key[:190],))
        row = cursor.fetchone()
        db.commit()
    finally:
        cursor.close()
        db.close()
    if row is None or (not row["found"] and utcnow() - row["looked_up_at"] > NOT_FOUND_RETRY):
        return None
    return row


def _cache_put(key: str, result: dict | None) -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""INSERT INTO geocode_cache (cache_key, latitude, longitude, label, found, looked_up_at)
                          VALUES (%s, %s, %s, %s, %s, %s)
                          ON DUPLICATE KEY UPDATE latitude = VALUES(latitude), longitude = VALUES(longitude),
                              label = VALUES(label), found = VALUES(found), looked_up_at = VALUES(looked_up_at)""",
                       (key[:190], result and result["latitude"], result and result["longitude"],
                        result and (result.get("label") or "")[:255], result is not None, utcnow()))
        db.commit()
    finally:
        cursor.close()
        db.close()


def pick_best_result(results: list[dict], near: tuple[float, float] | None = None,
                     max_km: float = DHAKA_RADIUS_KM) -> dict | None:
    """Choose the Nominatim search result that names an area.

    Areas (category place/boundary, e.g. suburb "Dhanmondi") beat single
    buildings or bus stops with the same name; then higher importance wins.
    Results further than max_km from `near` (default: Dhaka centre) are dropped.
    Returns {"latitude", "longitude", "label"} or None.
    """
    centre = near or DHAKA_CENTRE
    usable = []
    for r in results or []:
        try:
            lat, lng = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if haversine_km(centre[0], centre[1], lat, lng) > max_km:
            continue
        is_area = r.get("category") in {"place", "boundary"}
        usable.append((not is_area, -float(r.get("importance") or 0), lat, lng, r))
    if not usable:
        return None
    _, _, lat, lng, best = min(usable, key=lambda u: u[:2])
    label = best.get("display_name") or best.get("name") or ""
    return {"latitude": round(lat, 6), "longitude": round(lng, 6), "label": short_label(label)}


def short_label(display_name: str, parts: int = 3) -> str:
    """'Dhanmondi, Dhaka, Dhaka Metropolitan, ..., Bangladesh' -> 'Dhanmondi, Dhaka, Dhaka Metropolitan'."""
    return ", ".join([p.strip() for p in str(display_name).split(",") if p.strip()][:parts])


def place_name_from_address(address: dict) -> str | None:
    """Neighbourhood name from a Nominatim reverse result (suburb first)."""
    for key in ("suburb", "neighbourhood", "quarter", "city_district", "residential", "road", "city"):
        value = (address or {}).get(key)
        if value:
            return str(value)
    return None


AREA_KEYS = ("suburb", "neighbourhood", "quarter", "city_district", "residential", "town", "village", "city")
ROAD_NO_RE = re.compile(r"^(?:road|rd\.?)\s*(?:no\.?|#)?\s*([0-9][\w/-]*)$", re.IGNORECASE)


def place_fields(address: dict, name: str | None, category: str | None,
                 existing_areas: list[str]) -> dict:
    """Form fields from a Nominatim reverse result.

    area: an address part that is already a saved area name, else one in the
    built-in Dhaka list (its list spelling), else the suburb / neighbourhood.
    road_no: "Road 8A" -> "8A"; a named road ("Satmasjid Road") is kept whole.
    building_name: the building / shop name, else "House <number>".
    """
    parts = [str(address[k]) for k in AREA_KEYS if address.get(k)]
    saved = {normalize_place(a): a for a in existing_areas}
    area = next((saved[normalize_place(p)] for p in parts if normalize_place(p) in saved), None)
    if area is None:
        listed = next((known_place(p) for p in parts if known_place(p)), None)
        area = listed[0] if listed else (parts[0] if parts else None)
    road = address.get("road")
    road_no = None
    if road:
        m = ROAD_NO_RE.match(str(road).strip())
        road_no = (m.group(1) if m else str(road).strip())[:30]
    building = None
    if name and category in {"building", "amenity", "shop", "office", "tourism", "leisure"}:
        building = str(name)
    elif address.get("building"):
        building = str(address["building"])
    elif address.get("house_number"):
        building = f"House {address['house_number']}"
    label = ", ".join(x for x in (building, road and str(road), area) if x)
    return {"area": area[:120] if area else None, "road_no": road_no,
            "building_name": building[:120] if building else None, "label": label or None}


def reverse_details(latitude: float, longitude: float) -> dict | None:
    """Building-level Nominatim reverse result (address parts, name, category),
    cached by ~1 m. None = nothing there. Raises GeocodingUnavailable."""
    lat, lng = round(latitude, 5), round(longitude, 5)
    key = f"reverse18:{lat:.5f},{lng:.5f}"
    cached = _cache_get(key)
    if cached is not None:
        if not cached["found"]:
            return None
        try:
            return json.loads(cached["label"])
        except (TypeError, ValueError):
            pass  # unreadable cache entry: ask again
    data = _nominatim("reverse", {"lat": lat, "lon": lng, "zoom": 18, "addressdetails": 1})
    if not isinstance(data, dict) or data.get("error") or not data.get("address"):
        _cache_put(key, None)
        return None
    keep = {k: str(v)[:60] for k, v in data["address"].items()
            if k in AREA_KEYS or k in {"road", "house_number", "building"}}
    details = {"address": keep, "name": (data.get("name") or "")[:60] or None, "category": data.get("category")}
    text = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
    if len(text) > 255:  # the cache column holds 255 characters: keep the parts the form uses
        details["address"] = {k: v for k, v in keep.items()
                              if k in {"road", "house_number", "building", "suburb", "neighbourhood"}}
        text = json.dumps(details, ensure_ascii=False, separators=(",", ":"))[:255]
    _cache_put(key, {"latitude": lat, "longitude": lng, "label": text})
    return details


def geocode_search(query: str, near: tuple[float, float] | None = None,
                   max_km: float = DHAKA_RADIUS_KM) -> dict | None:
    """Coordinates of a place name in Bangladesh (cached). None = not found.
    Raises GeocodingUnavailable when the API cannot be reached."""
    key = f"search:{normalize_place(query)}"
    cached = _cache_get(key)
    if cached is not None:
        if not cached["found"]:
            return None
        hit = {"latitude": cached["latitude"], "longitude": cached["longitude"], "label": cached["label"]}
    else:
        results = _nominatim("search", {"q": query, "countrycodes": "bd", "limit": 5,
                                        "viewbox": DHAKA_VIEWBOX})
        hit = pick_best_result(results, None, DHAKA_RADIUS_KM)
        _cache_put(key, hit)
        if hit is None:
            return None
    if near and haversine_km(near[0], near[1], hit["latitude"], hit["longitude"]) > max_km:
        return None
    return hit


# Dhaka region box (west, north, east, south): search results inside it come first.
DHAKA_VIEWBOX = "90.20,23.95,90.60,23.60"
SEARCH_MEMO_SECONDS = 24 * 3600
_search_memo: dict[str, tuple[float, list[dict]]] = {}


def search_results(results: list[dict], limit: int = 6) -> list[dict]:
    """Map-search hits near Dhaka, in Nominatim's relevance order.

    Each hit: name, label (short address), latitude/longitude, kind
    ("area" for suburbs/neighbourhoods, otherwise "place") and bbox
    [south, north, west, east] so the map can show a whole area."""
    hits, seen = [], set()
    for r in results or []:
        try:
            lat, lng = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if haversine_km(DHAKA_CENTRE[0], DHAKA_CENTRE[1], lat, lng) > DHAKA_RADIUS_KM:
            continue
        label = short_label(r.get("display_name") or "", 4)
        if label in seen:
            continue
        seen.add(label)
        try:
            bbox = [float(x) for x in r.get("boundingbox") or []][:4] or None
        except (TypeError, ValueError):
            bbox = None
        hits.append({
            "name": r.get("name") or label.split(",")[0],
            "label": label,
            "latitude": round(lat, 6), "longitude": round(lng, 6),
            "kind": "area" if r.get("category") in {"place", "boundary"} else "place",
            "bbox": bbox if bbox and len(bbox) == 4 else None,
        })
        if len(hits) >= limit:
            break
    return hits


def search_places(query: str) -> list[dict]:
    """Places matching a search typed on the slot map (Dhaka region first).
    Kept in memory for a day so repeated searches do not call the API again.
    Raises GeocodingUnavailable when the API cannot be reached."""
    key = normalize_place(query)
    memo = _search_memo.get(key)
    if memo and clock.monotonic() - memo[0] < SEARCH_MEMO_SECONDS:
        return memo[1]
    # The live API is fussy: for "Jamuna Future Park" limit=10, countrycodes
    # alone or bounded=0 all returned nothing while limit=5 + Dhaka box found it.
    # So: Bangladesh + Dhaka box first, then the Dhaka box alone if nothing
    # near Dhaka came back. Results over 60 km from Dhaka are always dropped.
    hits: list[dict] = []
    for extra in ({"countrycodes": "bd"}, {}):
        results = _nominatim("search", {"q": query, "limit": 5, "viewbox": DHAKA_VIEWBOX, **extra})
        hits = search_results(results if isinstance(results, list) else [])
        if hits:
            break
    if len(_search_memo) > 500:  # keep the memory use small
        _search_memo.clear()
    _search_memo[key] = (clock.monotonic(), hits)
    return hits


NAME_NEAR_KM = 2.0  # a position is named after an area centre at most this far away
DETAIL_KEYS = ("neighbourhood", "quarter", "residential", "suburb")


def name_position(latitude: float, longitude: float,
                  places: list[tuple[str, float, float]], address: dict | None) -> dict:
    """Name a driver's position for "Preferred location".

    OpenStreetMap's neighbourhoods do not follow the names people use in Dhaka
    (it files Mohammadpur Town Hall under "Lalmatia" and Krishi Market under
    "Shyamoli"), so the nearest area centre wins: the built-in Dhaka list
    plus the saved parking areas. That also makes the name match an area that
    has slots. OpenStreetMap's local name is kept as `detail` (e.g. Bashbari),
    and is the name itself when no area centre is within NAME_NEAR_KM.
    """
    best = None
    for name, plat, plng in places:
        km = haversine_km(latitude, longitude, plat, plng)
        if best is None or km < best[0]:
            best = (km, name)
    address = address or {}
    if best and best[0] <= NAME_NEAR_KM:
        name = best[1]
        detail = next((str(address[k]) for k in DETAIL_KEYS
                       if address.get(k) and normalize_place(str(address[k])) != normalize_place(name)), None)
        return {"name": name, "detail": detail, "source": "nearest_area", "km": round(best[0], 2)}
    osm = place_name_from_address(address)
    return {"name": osm, "detail": None, "source": "osm" if osm else None, "km": None}


def locate_place(name: str) -> dict | None:
    """Where an area is: OpenStreetMap first, then the built-in Dhaka list.

    Returns {"latitude", "longitude", "source": "osm" | "dhaka_list", "label"} or None.
    A known Dhaka name only takes the OpenStreetMap point when it lies within
    LIST_MATCH_KM of the list point (guards against a same-named place elsewhere).
    """
    listed = known_place(name)
    near = (listed[1], listed[2]) if listed else None
    max_km = LIST_MATCH_KM if listed else DHAKA_RADIUS_KM
    queries = [f"{name}, Dhaka"]
    if listed and normalize_place(listed[0]) != normalize_place(name):
        queries.append(f"{listed[0]}, Dhaka")
    try:
        for query in queries:
            hit = geocode_search(query, near, max_km)
            if hit:
                return {**hit, "source": "osm"}
    except GeocodingUnavailable:
        pass
    if listed:
        return {"latitude": listed[1], "longitude": listed[2], "source": "dhaka_list",
                "label": f"{listed[0]} (built-in Dhaka list)"}
    return None


def areas_near(areas: list[dict], latitude: float, longitude: float,
               radius_km: float = NEARBY_KM) -> list[dict]:
    """Areas with coordinates within radius_km of a point, nearest first."""
    out = []
    for a in areas:
        if a.get("latitude") is None or a.get("longitude") is None:
            continue
        km = haversine_km(latitude, longitude, float(a["latitude"]), float(a["longitude"]))
        if km <= radius_km:
            out.append((km, a))
    return [a for _, a in sorted(out, key=lambda pair: pair[0])]
