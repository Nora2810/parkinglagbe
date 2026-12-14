"""Member 2 (Humaira): Host Analytics Dashboard & Parking Alerts, geocoding helpers."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException

from backend.app.members.member_2_places import (areas_near,
                                                 pick_best_result,
                                                 place_name_from_address,
                                                 short_label)
from backend.app.members.member_2_analytics import (area_status,
                                                    hour_label,
                                                    hours_touched,
                                                    local_range,
                                                    revenue_series,
                                                    utc_bounds,
                                                    week_start)


def test_pick_best_result_prefers_an_area_over_a_building():
    results = [
        {"lat": "23.7535", "lon": "90.3703", "category": "building", "importance": 0.3,
         "display_name": "gp center, Dhanmondi, Dhaka"},
        {"lat": "23.7479", "lon": "90.3745", "category": "place", "importance": 0.1,
         "display_name": "Dhanmondi, Dhaka, Dhaka Metropolitan, Dhaka District, Bangladesh"},
    ]
    best = pick_best_result(results)
    assert best == {"latitude": 23.7479, "longitude": 90.3745,
                    "label": "Dhanmondi, Dhaka, Dhaka Metropolitan"}


def test_pick_best_result_drops_places_far_from_dhaka():
    chattogram = {"lat": "22.3569", "lon": "91.7832", "category": "place", "importance": 0.5,
                  "display_name": "Chattogram"}
    assert pick_best_result([chattogram]) is None
    assert pick_best_result([]) is None
    assert pick_best_result([{"lat": "x", "lon": "y"}]) is None


def test_pick_best_result_respects_a_closer_limit():
    banani = {"lat": "23.7937", "lon": "90.4043", "category": "place", "importance": 0.2,
              "display_name": "Banani"}
    assert pick_best_result([banani], near=(23.7937, 90.4043), max_km=1) is not None
    assert pick_best_result([banani], near=(23.7479, 90.3745), max_km=1) is None


def test_labels_and_reverse_names():
    assert short_label("A, B, C, D, E") == "A, B, C"
    assert place_name_from_address({"road": "Road 8A", "suburb": "Dhanmondi"}) == "Dhanmondi"
    assert place_name_from_address({"road": "Road 8A"}) == "Road 8A"
    assert place_name_from_address({}) is None


def test_areas_near_sorts_by_distance_and_skips_unlocated():
    areas = [
        {"id": 1, "name": "Far", "latitude": 23.90, "longitude": 90.40},
        {"id": 2, "name": "Near", "latitude": 23.7480, "longitude": 90.3746},
        {"id": 3, "name": "No pin", "latitude": None, "longitude": None},
        {"id": 4, "name": "Close", "latitude": 23.7550, "longitude": 90.3750},
    ]
    assert [a["id"] for a in areas_near(areas, 23.7479, 90.3745)] == [2, 4]


def test_local_range_defaults_and_errors():
    today = date(2026, 12, 12)
    assert local_range(None, None, today) == (date(2026, 11, 13), today)
    assert local_range(date(2026, 12, 1), None, today) == (date(2026, 12, 1), today)
    with pytest.raises(HTTPException):
        local_range(date(2026, 12, 5), date(2026, 12, 1), today)
    with pytest.raises(HTTPException):
        local_range(date(2025, 1, 1), date(2026, 12, 1), today)


def test_utc_bounds_use_dhaka_time():
    # 1 Dec 00:00 in Dhaka is 30 Nov 18:00 UTC.
    assert utc_bounds(date(2026, 12, 1), date(2026, 12, 1)) == (
        datetime(2026, 11, 30, 18, 0), datetime(2026, 12, 1, 18, 0))


def test_hours_touched_in_dhaka_time():
    # 03:30-05:10 UTC is 09:30-11:10 in Dhaka -> hours 9, 10, 11.
    assert hours_touched(datetime(2026, 12, 1, 3, 30), datetime(2026, 12, 1, 5, 10)) == [9, 10, 11]
    assert hours_touched(datetime(2026, 12, 1, 5), datetime(2026, 12, 1, 5)) == []
    assert [hour_label(h) for h in (0, 9, 12, 23)] == ["12 AM", "9 AM", "12 PM", "11 PM"]


def test_week_starts_on_saturday():
    assert week_start(date(2026, 12, 12)) == date(2026, 12, 12)  # a Saturday
    assert week_start(date(2026, 12, 18)) == date(2026, 12, 12)  # the Friday after
    assert week_start(date(2026, 12, 11)) == date(2026, 12, 5)


def test_revenue_series_groups_by_day_week_and_month():
    rows = [
        {"amount": Decimal("100"), "paid_at": datetime(2026, 11, 30, 19, 0)},  # 1 Dec 01:00 Dhaka
        {"amount": Decimal("50.5"), "paid_at": datetime(2026, 12, 3, 6, 0)},
        {"amount": Decimal("10"), "paid_at": datetime(2026, 12, 20, 6, 0)},   # outside the range
    ]
    s = revenue_series(rows, date(2026, 11, 29), date(2026, 12, 4))
    assert [d["amount"] for d in s["daily"]] == [0, 0, 100, 0, 50.5, 0]
    assert [(w["date"], w["amount"]) for w in s["weekly"]] == [("2026-11-29", 150.5)]
    assert [(m["label"], m["amount"]) for m in s["monthly"]] == [("Nov 2026", 0), ("Dec 2026", 150.5)]


def test_area_status():
    assert area_status(0, 0) == "closed"
    assert area_status(4, 4) == "full"
    assert area_status(5, 4) == "almost_full"
    assert area_status(5, 1) == "ok"


def test_one_day_week_label():
    from backend.app.members.member_2_analytics import period_label
    assert period_label(date(2026, 11, 13), date(2026, 11, 13)) == "13 Nov"
    assert period_label(date(2026, 12, 5), date(2026, 12, 11)) == "05 Dec – 11 Dec"


def test_place_fields_from_a_map_click():
    from backend.app.members.member_2 import address_label
    from backend.app.members.member_2_places import place_fields
    address = {"road": "Road 8A", "house_number": "12", "residential": "Dhanmondi Residential Area",
               "quarter": "Modhubazar", "suburb": "Dhanmondi", "city": "Dhaka"}
    # An existing area name wins (any spelling), road number is extracted.
    f = place_fields(address, None, "highway", ["dhanmondi", "Gulshan"])
    assert f == {"area": "dhanmondi", "road_no": "8A", "building_name": "House 12",
                 "label": "House 12, Road 8A, dhanmondi"}
    # No saved area: the built-in Dhaka list spelling, a named road kept whole, building name used.
    f = place_fields({"road": "Satmasjid Road", "suburb": "Dhanmondi"}, "gp center", "building", [])
    assert (f["area"], f["road_no"], f["building_name"]) == ("Dhanmondi", "Satmasjid Road", "gp center")
    # Unknown suburb: used as it is.
    assert place_fields({"suburb": "Aftabnagar"}, None, "place", [])["area"] == "Aftabnagar"
    assert place_fields({}, None, None, [])["area"] is None
    assert address_label("Dhanmondi", "Satmasjid Road", None) == "Dhanmondi · Satmasjid Road"
    assert address_label("Dhanmondi", "8A", None) == "Dhanmondi · Road 8A"


def test_slot_point_needs_both_coordinates():
    from pydantic import ValidationError
    from backend.app.members.member_2 import SlotIn
    ok = SlotIn(area="Dhanmondi", floor="1", type="Car", latitude=23.75, longitude=90.37)
    assert (ok.latitude, ok.longitude) == (23.75, 90.37)
    with pytest.raises(ValidationError):
        SlotIn(area="Dhanmondi", floor="1", type="Car", latitude=23.75)


def test_map_search_results():
    from backend.app.members.member_2_places import search_results
    raw = [
        {"lat": "23.7509", "lon": "90.3935", "name": "Bashundhara City", "category": "shop",
         "display_name": "Bashundhara City, Panthapath, Kawran Bazar, Dhaka, Bangladesh",
         "boundingbox": ["23.7504", "23.7514", "90.3929", "90.3941"]},
        {"lat": "23.8193", "lon": "90.4526", "name": "Bashundhara R/A", "category": "place",
         "display_name": "Bashundhara R/A, Dhaka, Bangladesh"},
        {"lat": "22.35", "lon": "91.83", "name": "Bashundhara", "category": "shop",
         "display_name": "Bashundhara, Chattogram, Bangladesh"},   # too far from Dhaka
        {"lat": "23.7509", "lon": "90.3935", "name": "Bashundhara City", "category": "shop",
         "display_name": "Bashundhara City, Panthapath, Kawran Bazar, Dhaka, Bangladesh"},  # duplicate
        {"lat": "x", "lon": "90.4"},  # broken
    ]
    hits = search_results(raw)
    assert [h["name"] for h in hits] == ["Bashundhara City", "Bashundhara R/A"]
    assert hits[0]["kind"] == "place" and hits[0]["bbox"] == [23.7504, 23.7514, 90.3929, 90.3941]
    assert hits[0]["label"] == "Bashundhara City, Panthapath, Kawran Bazar, Dhaka"
    assert hits[1]["kind"] == "area" and hits[1]["bbox"] is None
    assert search_results(raw, limit=1)[0]["name"] == "Bashundhara City"


def test_slot_position_pin_or_area():
    from backend.app.members.member_2 import slot_position
    area = {"latitude": 23.7465, "longitude": 90.376}
    assert slot_position((23.7512345678, 90.3798765432), area) == (23.751235, 90.379877, "pin")
    assert slot_position(None, area) == (23.7465, 90.376, "area")
    assert slot_position(None, {"latitude": None, "longitude": None}) == (None, None, "area")


def test_position_named_after_nearest_area():
    from backend.app.members.member_2_places import DHAKA_PLACES, name_position
    places = [(n, lat, lng) for n, (lat, lng) in DHAKA_PLACES.items()]
    # Real OpenStreetMap answers: it calls these Lalmatia / Shyamoli.
    town_hall = name_position(23.7608, 90.3655, places, {"suburb": "Lalmatia", "quarter": "Bashbari"})
    assert (town_hall["name"], town_hall["detail"], town_hall["source"]) == ("Mohammadpur", "Bashbari", "nearest_area")
    bus_stand = name_position(23.7578, 90.3612, places, {"neighbourhood": "Chanmia Housing", "suburb": "Lalmatia"})
    assert bus_stand["name"] == "Mohammadpur" and bus_stand["detail"] == "Chanmia Housing"
    assert name_position(23.7644, 90.3585, places, {"suburb": "Shyamoli"})["name"] == "Mohammadpur"  # Krishi Market
    assert name_position(23.7745, 90.3657, places, {"suburb": "Shyamoli"})["name"] == "Shyamoli"
    assert name_position(23.7555, 90.3685, places, {"suburb": "Lalmatia"})["name"] == "Lalmatia"
    # A saved parking area counts too.
    assert name_position(23.8201, 90.3655, places + [("Pallabi Lot", 23.8205, 90.3650)], {})["name"] == "Pallabi Lot"
    # Far from every centre: OpenStreetMap's name, or nothing.
    far = name_position(24.5, 90.0, places, {"suburb": "Somewhere"})
    assert (far["name"], far["source"]) == ("Somewhere", "osm")
    assert name_position(24.5, 90.0, places, {})["name"] is None
