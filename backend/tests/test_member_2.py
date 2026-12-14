"""Unit tests for Member 2's pure helpers (no database needed).

Run from the project root:  python -m pytest backend/tests -q
"""

import pytest
from pydantic import ValidationError

from backend.app.members.member_2 import (SlotIn,
                                          address_label,
                                          floor_level,
                                          match_areas,
                                          within_reach,
                                          next_slot_code,
                                          rank_candidates)
from backend.app.members.member_2_places import DHAKA_PLACES, haversine_km, known_place
from backend.app.members.member_2_assign import AssignRequest

DHANMONDI = (23.7461, 90.3742)
GULSHAN = (23.7925, 90.4078)
MOTIJHEEL = (23.7330, 90.4172)


def slot(id_, code, area_id, floor, pos):
    return {"id": id_, "code": code, "area_id": area_id, "floor": floor,
            "latitude": pos[0], "longitude": pos[1]}


# ---- Module 1 F2: slot administration helpers -------------------------------

def test_next_slot_code_starts_at_101_and_increments():
    assert next_slot_code("Dhanmondi", []) == "D-101"
    assert next_slot_code("dhanmondi", ["D-101", "D-107", "G-300", "D-abc"]) == "D-108"
    assert next_slot_code("  42 Banani", []) == "B-101"
    assert next_slot_code("১২৩", []) == "S-101"  # no ASCII letter -> S


def test_address_label():
    assert address_label("Gulshan", "11", "Orchid Plaza") == "Gulshan · Road 11 · Orchid Plaza"
    assert address_label("Gulshan", None, None) == "Gulshan"


def test_slot_in_normalises_and_validates():
    data = SlotIn.model_validate({"area": "  Dhan   mondi ", "floor": "b2", "type": "Car",
                                  "road_no": " ", "building_name": "Orchid  Plaza"})
    assert data.area == "Dhan mondi"
    assert data.floor == "B2"
    assert data.road_no is None
    assert data.building_name == "Orchid Plaza"
    assert data.status.value == "active"
    with pytest.raises(ValidationError):
        SlotIn.model_validate({"area": "Gulshan", "floor": "2nd floor!", "type": "Car"})
    with pytest.raises(ValidationError):
        SlotIn.model_validate({"area": "Gulshan", "floor": "1", "type": "Truck"})


# ---- Module 2 F2: nearest-slot ranking --------------------------------------

def test_haversine_km():
    assert haversine_km(*DHANMONDI, *DHANMONDI) == pytest.approx(0)
    # Dhanmondi to Gulshan is roughly 6 km.
    assert 5 < haversine_km(*DHANMONDI, *GULSHAN) < 7


@pytest.mark.parametrize("floor, level", [
    ("G", 0), ("0", 0), ("1", 1), ("3", 3), ("B1", 1), ("b2", 2), ("LG1", 1), ("?", 99),
])
def test_floor_level(floor, level):
    assert floor_level(floor) == level


def test_preferred_area_first_then_lowest_floor():
    candidates = [
        slot(1, "D-103", 1, "B2", DHANMONDI),
        slot(2, "G-201", 2, "G", GULSHAN),
        slot(3, "D-101", 1, "1", DHANMONDI),
    ]
    ranked = rank_candidates(candidates, preferred_area_ids={1}, origin=DHANMONDI)
    assert [s["code"] for s in ranked] == ["D-101", "D-103", "G-201"]
    assert ranked[0]["distance_km"] == 0


def test_falls_back_to_next_nearest_area_when_preferred_is_full():
    # Preferred area 1 (Dhanmondi) has no free slot: nearest other area wins.
    candidates = [
        slot(10, "G-201", 2, "1", GULSHAN),
        slot(11, "M-101", 3, "1", MOTIJHEEL),
    ]
    ranked = rank_candidates(candidates, preferred_area_ids={1}, origin=DHANMONDI)
    nearest = min(candidates, key=lambda s: haversine_km(*DHANMONDI, s["latitude"], s["longitude"]))
    assert ranked[0]["code"] == nearest["code"]
    assert ranked[0]["distance_km"] <= ranked[1]["distance_km"]


def test_driver_location_changes_the_ranking_inside_an_area():
    # Two buildings in the same area; the driver stands next to the second one.
    near_driver = (23.7500, 90.3800)
    candidates = [
        slot(1, "D-101", 1, "G", DHANMONDI),
        slot(2, "D-201", 1, "G", near_driver),
    ]
    ranked = rank_candidates(candidates, preferred_area_ids={1}, origin=near_driver)
    assert ranked[0]["code"] == "D-201"


def test_slots_without_coordinates_go_last_and_no_origin_uses_floor():
    candidates = [
        {"id": 1, "code": "X-102", "area_id": 2, "floor": "3", "latitude": None, "longitude": None},
        slot(2, "G-201", 2, "2", GULSHAN),
    ]
    ranked = rank_candidates(candidates, preferred_area_ids={9}, origin=DHANMONDI)
    assert [s["code"] for s in ranked] == ["G-201", "X-102"]

    ranked = rank_candidates(candidates, preferred_area_ids={9}, origin=None)
    assert [s["code"] for s in ranked] == ["G-201", "X-102"]  # floor 2 before floor 3


# ---- Module 2 F2: typed preferred location ----------------------------------

AREAS = [
    {"id": 1, "name": "Dhanmondi", "address": "Road 27, Dhanmondi"},
    {"id": 2, "name": "Gulshan", "address": "Gulshan Avenue"},
    {"id": 3, "name": "Gulshan 2", "address": "Gulshan Circle 2"},
    {"id": 4, "name": "Motijheel", "address": "Shapla Chattar"},
]


@pytest.mark.parametrize("query, expected", [
    ("Dhanmondi", [1]),
    ("  dhanMONDI ", [1]),       # case and spaces do not matter
    ("dhan", [1]),               # partial name
    ("road 27", [1]),            # matches the address too
    ("gulshan", [2, 3]),         # every area with that name
    ("Gulshan 2", [3]),
    ("parking near motijheel", [4]),  # falls back to individual words
    ("Uttara", []),
    ("", []),
])
def test_match_areas(query, expected):
    assert [a["id"] for a in match_areas(query, AREAS)] == expected


def test_typed_location_slots_first_even_if_another_area_is_closer_to_origin():
    candidates = [
        slot(1, "G-201", 2, "G", GULSHAN),
        slot(2, "G2-301", 3, "1", GULSHAN),
        slot(3, "D-101", 1, "B2", DHANMONDI),
    ]
    ranked = rank_candidates(candidates, preferred_area_ids={2, 3}, origin=DHANMONDI)
    assert [s["code"] for s in ranked] == ["G-201", "G2-301", "D-101"]
    assert [s["in_location"] for s in ranked] == [True, True, False]


def test_assign_request_cleans_location():
    window = {"vehicle_type": "Car", "start_at": "2030-01-01T08:00:00Z", "end_at": "2030-01-01T10:00:00Z"}
    assert AssignRequest(location="  Dhan   mondi ", **window).location == "Dhan mondi"
    with pytest.raises(ValidationError):
        AssignRequest(location="  ", **window)
    with pytest.raises(ValidationError):
        AssignRequest(location="--", **window)


def test_only_slots_around_the_location_are_kept():
    kalabagan = (23.7495, 90.3835)  # ~1 km from Dhanmondi
    candidates = [
        slot(1, "G-201", 2, "1", GULSHAN),      # ~6.2 km away: too far
        slot(2, "K-101", 5, "G", kalabagan),
        {"id": 3, "code": "X-101", "area_id": 6, "floor": "G", "latitude": None, "longitude": None},
    ]
    kept = within_reach(rank_candidates(candidates, preferred_area_ids={1}, origin=DHANMONDI), radius_km=3)
    assert [s["code"] for s in kept] == ["K-101"]

    candidates.append(slot(4, "D-101", 1, "B2", DHANMONDI))
    kept = within_reach(rank_candidates(candidates, preferred_area_ids={1}, origin=DHANMONDI), radius_km=3)
    assert [s["code"] for s in kept] == ["D-101", "K-101"]


# ---- Built-in Dhaka area coordinates ---------------------------------------

@pytest.mark.parametrize("typed, expected", [
    ("Banani", "Banani"),
    ("  banani ", "Banani"),             # case and spaces ignored
    ("Banani Road 11", "Banani"),        # area name inside a longer text
    ("Gulshan 2 Circle", "Gulshan 2"),   # longest matching name wins
    ("gulshan", "Gulshan"),
    ("kawran bazar", "Karwan Bazar"),    # other spelling
    ("Mirpur 10", "Mirpur 10"),
    ("Uttara Sector 7", "Uttara"),
    ("Narnia", None),
    ("", None),
])
def test_known_place(typed, expected):
    found = known_place(typed)
    assert (found[0] if found else None) == expected
    if found:
        assert found[1:] == DHAKA_PLACES[expected]


def test_dhaka_places_are_inside_dhaka():
    for name, (lat, lng) in DHAKA_PLACES.items():
        assert 23.6 < lat < 23.95 and 90.3 < lng < 90.5, name
    # Banani is next to Gulshan, Uttara is far north.
    assert haversine_km(*DHAKA_PLACES["Banani"], *DHAKA_PLACES["Gulshan"]) < 1
    assert haversine_km(*DHAKA_PLACES["Uttara"], *DHAKA_PLACES["Dhanmondi"]) > 10


def test_slot_rate_is_optional_positive_and_two_decimals():
    base = {"area": "Gulshan", "floor": "1", "type": "Car"}
    assert SlotIn.model_validate(base).hourly_rate is None
    assert str(SlotIn.model_validate({**base, "hourly_rate": "150.5"}).hourly_rate) == "150.5"
    for bad in (0, -10, "abc", 100001, "12.345"):
        with pytest.raises(ValidationError):
            SlotIn.model_validate({**base, "hourly_rate": bad})
