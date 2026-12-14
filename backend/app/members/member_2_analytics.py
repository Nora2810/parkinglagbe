"""Humaira Fairuj (23201567) · Member 2: host analytics and parking alerts.

Host Analytics Dashboard & Parking Alerts (host)
    GET    /api/v1/host/analytics?from=&to=   peak hours, most-used slots, revenue per
                                              day / week / month for the chosen dates
    GET    /api/v1/host/analytics/live        parking alerts (full areas, overstaying
                                              vehicles, slots in maintenance) and one
                                              map marker per area: live vacancy,
                                              overstays and revenue
    POST   /api/v1/host/analytics/areas/{id}/locate   look an area up on the map again

    Map positions come from member_2_places.py (OpenStreetMap).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentHost
from backend.app.members.member_3 import SlotStatus
from backend.app.members.member_2 import sync_slot_positions
from backend.app.members.member_2_places import (
    DHAKA_RADIUS_KM, geocode_search, GeocodingUnavailable, known_place, LIST_MATCH_KM,
    normalize_place,
)


# ===========================================================================
# Host Analytics Dashboard & Parking Alerts
# ===========================================================================

analytics_router = APIRouter(prefix="/api/v1/host/analytics", tags=["member 2: host analytics"])
DHAKA_TZ = timezone(timedelta(hours=6), "Asia/Dhaka")  # Bangladesh: UTC+6, no daylight saving
MAX_RANGE_DAYS = 366
ALMOST_FULL = 0.8               # an area this full (or more) is flagged as almost full


# ---------------------------------------------------------------------------
# Analytics helpers (pure; unit tested)
# ---------------------------------------------------------------------------


def local_range(date_from: date | None, date_to: date | None, today: date) -> tuple[date, date]:
    """Dates chosen by the host (Dhaka time). Default: the last 30 days."""
    end = date_to or today
    start = date_from or (end - timedelta(days=29))
    if start > end:
        raise HTTPException(status_code=422, detail="The From date must be on or before the To date.")
    if (end - start).days + 1 > MAX_RANGE_DAYS: # range can go up to 366 days. (1 year) for revenue and occupancy reports
        raise HTTPException(status_code=422, detail=f"Choose at most {MAX_RANGE_DAYS} days.")
    return start, end


def utc_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """[start 00:00, day after end 00:00) in Dhaka time, as naive UTC for MySQL."""
    def to_utc(d: date) -> datetime:
        return datetime.combine(d, time.min, DHAKA_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    return to_utc(start), to_utc(end + timedelta(days=1))


def to_local(value: datetime) -> datetime:
    """Naive UTC from MySQL -> Dhaka time."""
    return value.replace(tzinfo=timezone.utc).astimezone(DHAKA_TZ)

#peak hour bars
def hours_touched(start: datetime, end: datetime, cap: int = 24 * MAX_RANGE_DAYS) -> list[int]:
    """Hours of the day (0-23, Dhaka time) a stay from start to end (naive UTC) covers."""
    if end <= start:
        return []
    h = to_local(start).replace(minute=0, second=0, microsecond=0)
    stop = to_local(end)
    out = []
    while h < stop and len(out) < cap:
        out.append(h.hour)
        h += timedelta(hours=1)
    return out


def hour_label(hour: int) -> str:
    return f"{(hour % 12) or 12} {'AM' if hour < 12 else 'PM'}"


def week_start(d: date) -> date:
    """Weeks run Saturday to Friday, as in Bangladesh."""
    return d - timedelta(days=(d.weekday() - 5) % 7)

#the revenue chart data for the host analytics dashboard.
def revenue_series(rows: list[dict], start: date, end: date) -> dict:
    """Paid amounts grouped per day, per week and per month (Dhaka time), zeros included."""
    daily = {start + timedelta(days=i): Decimal("0") for i in range((end - start).days + 1)}
    for r in rows:
        day = to_local(r["paid_at"]).date()
        if day in daily:
            daily[day] += Decimal(str(r["amount"]))
    weekly: dict[date, Decimal] = {}
    monthly: dict[tuple[int, int], Decimal] = {}
    for day, amount in daily.items():
        weekly[week_start(day)] = weekly.get(week_start(day), Decimal("0")) + amount
        monthly[(day.year, day.month)] = monthly.get((day.year, day.month), Decimal("0")) + amount
    return {
        "daily": [{"label": d.strftime("%d %b"), "date": d.isoformat(), "amount": float(a)}
                  for d, a in daily.items()],
        "weekly": [{"label": period_label(max(w, start), min(w + timedelta(days=6), end)),
                    "date": max(w, start).isoformat(), "amount": float(a)} for w, a in weekly.items()],
        "monthly": [{"label": date(y, m, 1).strftime("%b %Y"), "date": date(y, m, 1).isoformat(),
                     "amount": float(a)} for (y, m), a in monthly.items()],
    }


def period_label(first: date, last: date) -> str:
    """'05 Dec – 11 Dec', or just '13 Nov' for a one-day part of a week."""
    return first.strftime("%d %b") if first == last else f"{first.strftime('%d %b')} – {last.strftime('%d %b')}"


def area_status(active: int, occupied: int) -> str:
    """full / almost_full / ok, or closed when every slot is in maintenance."""
    if active <= 0:
        return "closed"
    if occupied >= active:
        return "full"
    if occupied / active >= ALMOST_FULL:
        return "almost_full"
    return "ok"


# ---------------------------------------------------------------------------
# Analytics queries
# ---------------------------------------------------------------------------

# Money received, per slot: Member 4's payments table plus older payments kept
# only on the booking / fine row (same rules as Member 4's payment history).
REVENUE_ROWS = """
    SELECT r.slot_id, r.kind, r.amount, r.paid_at FROM (
        SELECT COALESCE(b.slot_id, x.slot_id, w.slot_id) AS slot_id, p.kind, p.amount,
               COALESCE(p.paid_at, p.created_at) AS paid_at
        FROM payments p
        LEFT JOIN bookings b ON p.kind = 'booking' AND b.id = p.ref_id
        LEFT JOIN violations x ON p.kind = 'fine' AND x.id = p.ref_id
        LEFT JOIN parking_sessions w ON p.kind = 'walkin' AND w.id = p.ref_id
        WHERE p.status = 'paid'
        UNION ALL
        SELECT b.slot_id, 'booking' AS kind, d.amount, d.paid_at
        FROM bookings b JOIN prebooking_details d ON d.booking_id = b.id
        WHERE d.payment_status = 'paid' AND d.paid_at IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'booking' AND p.ref_id = b.id
                          AND p.status IN ('paid', 'refund_due'))
        UNION ALL
        SELECT x.slot_id, 'fine' AS kind, x.amount, x.paid_at
        FROM violations x
        WHERE x.status = 'paid' AND x.paid_at IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'fine' AND p.ref_id = x.id
                          AND p.status IN ('paid', 'refund_due'))
    ) r
    WHERE r.paid_at >= %s AND r.paid_at < %s
"""

# Time a slot was in use: attendant-recorded stays (entry to exit, or until
# now if still parked) plus confirmed bookings nobody checked in for yet.
USAGE_ROWS = """
    SELECT ps.slot_id, ps.entry_at AS start_at, CAST(COALESCE(ps.exit_at, %s) AS DATETIME) AS end_at
    FROM parking_sessions ps
    WHERE ps.entry_at < %s AND COALESCE(ps.exit_at, %s) > %s
    UNION ALL
    SELECT b.slot_id, b.start_at, b.end_at
    FROM bookings b
    WHERE b.status = 'confirmed' AND b.start_at < %s AND b.end_at > %s
      AND NOT EXISTS (SELECT 1 FROM parking_sessions ps WHERE ps.booking_id = b.id)
"""


def _revenue_rows(cursor, start_utc: datetime, end_utc: datetime) -> list[dict]:
    cursor.execute(REVENUE_ROWS, (start_utc, end_utc))
    return list(cursor.fetchall())


def _money(rows: list[dict]) -> float:
    return float(sum((Decimal(str(r["amount"])) for r in rows), Decimal("0")))


@analytics_router.get("")
def host_analytics(
    host: CurrentHost,
    date_from: date | None = Query(None, alias="from", description="First day (Dhaka time), YYYY-MM-DD"),
    date_to: date | None = Query(None, alias="to", description="Last day (Dhaka time), YYYY-MM-DD"),
) -> dict:
    """Peak hours, most-used slots and daily / weekly / monthly revenue for the
    chosen dates. Covers the same slots as the Parking Slots list."""
    now = utcnow()
    today = to_local(now).date()
    start, end = local_range(date_from, date_to, today)
    start_utc, end_utc = utc_bounds(start, end)
    usage_end = min(end_utc, now)  # usage only counts time that has already passed

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        revenue = _revenue_rows(cursor, start_utc, end_utc)
        # Fixed cards: today, this week (from Saturday) and this month so far.
        first = min(week_start(today), today.replace(day=1))
        recent = _revenue_rows(cursor, utc_bounds(first, today)[0], now + timedelta(minutes=1))
        usage: list[dict] = []
        if usage_end > start_utc:
            cursor.execute(USAGE_ROWS, (now, usage_end, now, start_utc, usage_end, start_utc))
            usage = list(cursor.fetchall())
        cursor.execute("""SELECT s.id, s.code, s.floor, s.slot_type, s.status, a.name AS area
                          FROM slots s JOIN parking_areas a ON a.id = s.area_id""")
        slots = {int(r["id"]): r for r in cursor.fetchall()}
    finally:
        cursor.close()
        db.close()

    # Peak hours and per-slot use (stays clipped to the chosen dates).
    hours = [0] * 24
    per_slot: dict[int, dict] = {}
    for u in usage:
        s, e = max(u["start_at"], start_utc), min(u["end_at"], usage_end)
        if e <= s:
            continue
        for h in hours_touched(s, e): #calculates parking slots used in a hour
            hours[h] += 1
        stat = per_slot.setdefault(int(u["slot_id"]), {"uses": 0, "hours": 0.0, "revenue": Decimal("0")})
        stat["uses"] += 1
        stat["hours"] += (e - s).total_seconds() / 3600
    for r in revenue:
        if r["slot_id"] is not None:
            stat = per_slot.setdefault(int(r["slot_id"]), {"uses": 0, "hours": 0.0, "revenue": Decimal("0")})
            stat["revenue"] += Decimal(str(r["amount"]))

    top = sorted(((sid, st) for sid, st in per_slot.items() if sid in slots and st["uses"] > 0),
                 key=lambda pair: (-pair[1]["uses"], -pair[1]["hours"], slots[pair[0]]["code"]))[:8] # calculates top 8 busiest slots
    busiest = max(range(24), key=lambda h: hours[h]) if any(hours) else None

    def in_days(first_day: date) -> float:
        lo = utc_bounds(first_day, today)[0]
        return _money([r for r in recent if r["paid_at"] >= lo])

    return {
        "range": {"from": start.isoformat(), "to": end.isoformat(), "days": (end - start).days + 1,
                  "timezone": "Asia/Dhaka (UTC+6)"},
        "currency": "BDT",
        "revenue": {
            "total": _money(revenue),
            "by_kind": {kind: _money([r for r in revenue if r["kind"] == kind])
                        for kind in ("booking", "fine", "walkin")},
            "payments": len(revenue),
            "today": in_days(today), "this_week": in_days(week_start(today)),
            "this_month": in_days(today.replace(day=1)),
            **revenue_series(revenue, start, end),
        },
        "peak_hours": [{"hour": h, "label": hour_label(h), "count": hours[h]} for h in range(24)],
        "busiest_hour": None if busiest is None else {"hour": busiest, "label": hour_label(busiest),
                                                      "count": hours[busiest]},
        "usage": {"stays": sum(st["uses"] for st in per_slot.values()),
                  "hours": round(sum(st["hours"] for st in per_slot.values()), 1),
                  "slots_used": sum(1 for st in per_slot.values() if st["uses"] > 0)},
        "top_slots": [{"slot_id": sid, "code": slots[sid]["code"], "area": slots[sid]["area"],
                       "floor": slots[sid]["floor"], "type": slots[sid]["slot_type"],
                       "status": slots[sid]["status"], "uses": st["uses"],
                       "hours": round(st["hours"], 1), "revenue": float(st["revenue"])}
                      for sid, st in top],
    }


@analytics_router.get("/live")
def host_live(
    host: CurrentHost,
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
) -> dict:
    """Parking alerts (full areas, overstaying vehicles, slots in maintenance)
    and one map marker per area with its live vacancy, overstays and revenue
    for the chosen dates."""
    now = utcnow()
    start, end = local_range(date_from, date_to, to_local(now).date())
    start_utc, end_utc = utc_bounds(start, end)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT s.id, s.code, s.floor, s.slot_type, s.status, s.updated_at,
                   a.id AS area_id, a.name AS area, a.latitude, a.longitude,
                   a.location_source, a.location_label,
                   EXISTS (SELECT 1 FROM parking_sessions ps
                           WHERE ps.slot_id = s.id AND ps.exit_at IS NULL) AS parked,
                   EXISTS (SELECT 1 FROM bookings b WHERE b.slot_id = s.id
                           AND b.status IN ('pending', 'confirmed')
                           AND b.start_at <= %s AND b.end_at > %s) AS reserved
            FROM slots s JOIN parking_areas a ON a.id = s.area_id
            ORDER BY a.name, s.code""", (now, now)) #get all slots
        slots = list(cursor.fetchall())
        cursor.execute("""
            SELECT ps.id AS session_id, ps.slot_id, ps.vehicle_plate, ps.entry_at,
                   b.end_at AS booking_end, s.code AS slot_code, a.name AS area,
                   u.full_name AS driver_name
            FROM parking_sessions ps
            JOIN bookings b ON b.id = ps.booking_id
            JOIN slots s ON s.id = ps.slot_id JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN booking_owners o ON o.booking_id = b.id
            LEFT JOIN users u ON u.id = o.user_id
            WHERE ps.exit_at IS NULL AND b.end_at < %s
            ORDER BY b.end_at""", (now,)) #finding overstaying vehicles (parked after booking end time)
        overstays = list(cursor.fetchall())
        revenue = _revenue_rows(cursor, start_utc, end_utc)
    finally:
        cursor.close()
        db.close()

    slot_area = {int(s["id"]): int(s["area_id"]) for s in slots}
    areas: dict[int, dict] = {}
    for s in slots:
        a = areas.setdefault(int(s["area_id"]), {
            "id": int(s["area_id"]), "name": s["area"],
            "latitude": s["latitude"], "longitude": s["longitude"],
            "location_source": s["location_source"] or ("dhaka_list" if s["latitude"] is not None else None),
            "location_label": s["location_label"],
            "slots": 0, "active": 0, "maintenance": 0, "occupied": 0, "overstays": 0,
            "revenue": Decimal("0")})
        a["slots"] += 1
        if s["status"] == SlotStatus.MAINTENANCE.value:
            a["maintenance"] += 1
        else:
            a["active"] += 1
            if s["parked"] or s["reserved"]:
                a["occupied"] += 1
    for o in overstays:
        area_id = slot_area.get(int(o["slot_id"]))
        if area_id in areas:
            areas[area_id]["overstays"] += 1
    for r in revenue:
        area_id = slot_area.get(int(r["slot_id"])) if r["slot_id"] is not None else None
        if area_id in areas:
            areas[area_id]["revenue"] += Decimal(str(r["amount"]))

    out_areas = []
    for a in areas.values():
        status = area_status(a["active"], a["occupied"])
        problems = []
        if status == "full":
            problems.append("full")
        if a["overstays"]:
            problems.append(f"{a['overstays']} overstaying")
        if a["maintenance"]:
            problems.append(f"{a['maintenance']} in maintenance")
        out_areas.append({**a, "revenue": float(a["revenue"]),
                          "vacant": max(0, a["active"] - a["occupied"]),
                          "occupancy": round(a["occupied"] / a["active"], 2) if a["active"] else None,
                          "status": status, "problems": problems,
                          "located": a["latitude"] is not None and a["longitude"] is not None})

    def minutes_over(end_at: datetime) -> int:
        return int((now - end_at).total_seconds() // 60)

    return {
        "checked_at": now.replace(tzinfo=timezone.utc),
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "currency": "BDT",
        "alerts": {
            "full_areas": [a for a in out_areas if a["status"] == "full"],
            "almost_full_areas": [a for a in out_areas if a["status"] == "almost_full"],
            "overstays": [{"session_id": o["session_id"], "vehicle_plate": o["vehicle_plate"],
                           "slot_code": o["slot_code"], "area": o["area"], "driver_name": o["driver_name"],
                           "booking_end": o["booking_end"].replace(tzinfo=timezone.utc),
                           "entry_at": o["entry_at"].replace(tzinfo=timezone.utc),
                           "minutes_over": minutes_over(o["booking_end"])} for o in overstays],
            "maintenance": [{"slot_id": s["id"], "code": s["code"], "area": s["area"], "floor": s["floor"],
                             "type": s["slot_type"],
                             "since": s["updated_at"].replace(tzinfo=timezone.utc) if s["updated_at"] else None}
                            for s in slots if s["status"] == SlotStatus.MAINTENANCE.value],
        },
        "areas": sorted(out_areas, key=lambda a: a["name"].lower()),
    }


@analytics_router.post("/areas/{area_id}/locate")
def locate_area(area_id: int, host: CurrentHost) -> dict:
    """Look an area up on OpenStreetMap again (the host's "Locate" button)."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id, name FROM parking_areas WHERE id = %s", (area_id,))
        area = cursor.fetchone()
        if area is None:
            raise HTTPException(status_code=404, detail="Area not found.")
        listed = known_place(area["name"])
        try:
            # A manual retry skips a cached "not found".
            key = f"search:{normalize_place(area['name'] + ', Dhaka')}"
            cursor.execute("DELETE FROM geocode_cache WHERE cache_key = %s AND found = 0", (key,))
            db.commit()
            hit = geocode_search(f"{area['name']}, Dhaka", (listed[1], listed[2]) if listed else None,
                                 LIST_MATCH_KM if listed else DHAKA_RADIUS_KM)
        except GeocodingUnavailable:
            raise HTTPException(status_code=503, detail=(
                "OpenStreetMap could not be reached. Check the internet connection and try again."))
        if not hit:
            raise HTTPException(status_code=404, detail=(
                f'OpenStreetMap has no place called "{area["name"]}" in Dhaka. '
                "Rename the area to a known place name (e.g. Dhanmondi) to show it on the map."))
        cursor.execute("""UPDATE parking_areas SET latitude = %s, longitude = %s,
                          location_source = 'osm', location_label = %s WHERE id = %s""",
                       (hit["latitude"], hit["longitude"], hit["label"], area_id))
        sync_slot_positions(cursor, area_id)
        db.commit()
        return {"id": area_id, "name": area["name"], **hit, "location_source": "osm"}
    finally:
        cursor.close()
        db.close()
