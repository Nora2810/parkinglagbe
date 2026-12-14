"""Common: the host Dashboard (the host's home page in the host panel).

    GET /api/v1/host/slots/dashboard   slot counts, who is parked now, bookings per
                                       area and the next bookings

Moved out of member_2.py (Member 2's features are slot administration,
auto-assignment, host analytics and vouchers). The URL is unchanged.
main.py includes this router BEFORE Member 2's slot router, so "dashboard"
is not read as a slot id by GET /api/v1/host/slots/{slot_id}.
"""

from __future__ import annotations

from fastapi import APIRouter

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentHost
from backend.app.members.member_3 import SlotStatus

router = APIRouter(prefix="/api/v1/host/slots", tags=["host dashboard"])


@router.get("/dashboard")
def host_dashboard(host: CurrentHost) -> dict:
    """Overview for the host panel: slot counts, who is parked now, bookings per
    area and the next bookings. Covers the same slots as the Parking Slots list."""
    now = utcnow()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT status, COUNT(*) AS n FROM slots GROUP BY status")
        by_status = {row["status"]: int(row["n"]) for row in cursor.fetchall()}
        cursor.execute("SELECT COUNT(DISTINCT slot_id) AS n FROM parking_sessions WHERE exit_at IS NULL")
        occupied = int(cursor.fetchone()["n"] or 0)
        cursor.execute("""SELECT status, COUNT(*) AS n FROM bookings
                          WHERE status IN ('pending', 'confirmed') AND end_at > %s
                          GROUP BY status""", (now,))
        upcoming_by_status = {row["status"]: int(row["n"]) for row in cursor.fetchall()}
        cursor.execute("""
            SELECT a.name AS area, COUNT(*) AS slots,
                   SUM(s.status = 'active') AS active,
                   SUM(s.status = 'maintenance') AS maintenance,
                   COALESCE(SUM(u.n), 0) AS upcoming
            FROM slots s JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN (SELECT slot_id, COUNT(*) AS n FROM bookings
                       WHERE status IN ('pending', 'confirmed') AND end_at > %s
                       GROUP BY slot_id) u ON u.slot_id = s.id
            GROUP BY a.name ORDER BY a.name""", (now,))
        areas = [{"area": row["area"], "slots": int(row["slots"]), "active": int(row["active"] or 0),
                  "maintenance": int(row["maintenance"] or 0), "upcoming_bookings": int(row["upcoming"] or 0)}
                 for row in cursor.fetchall()]
        cursor.execute("""
            SELECT b.id, s.code AS slot_code, a.name AS area, s.slot_type, b.vehicle_plate,
                   b.start_at, b.end_at, b.status, u.full_name AS driver_name
            FROM bookings b JOIN slots s ON s.id = b.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN booking_owners o ON o.booking_id = b.id
            LEFT JOIN users u ON u.id = o.user_id
            WHERE b.status IN ('pending', 'confirmed') AND b.end_at > %s
            ORDER BY b.start_at LIMIT 10""", (now,))
        next_bookings = list(cursor.fetchall())
    finally:
        cursor.close()
        db.close()

    maintenance = by_status.get(SlotStatus.MAINTENANCE.value, 0)
    total = sum(by_status.values())
    return {
        "summary": {
            "total": total, "active": total - maintenance, "maintenance": maintenance,
            "occupied_now": occupied,
            "upcoming_bookings": sum(upcoming_by_status.values()),
            "pending_bookings": upcoming_by_status.get("pending", 0),
        },
        "areas": areas,
        "next_bookings": next_bookings,
    }
