"""Profile for every signed-in user (driver, host, attendant, admin).

    GET    /api/v1/profile                 my details (+ vehicles for drivers, + slots for hosts)
    PUT    /api/v1/profile                 edit name, phone number and NID number
    POST   /api/v1/profile/photo           upload / replace my profile picture (JPG, PNG, WEBP)
    GET    /api/v1/profile/photo           my profile picture
    DELETE /api/v1/profile/photo           remove my profile picture
    GET    /api/v1/admin/users/{id}/photo  any user's picture (system admin only)

Name, phone and NID come from Create account and can be edited here. Email is
the sign-in name, so it is shown but not edited. A driver's licence number and
papers come from vehicle registration; a host's slots are the ones they added.
Pictures are stored in backend/uploads/profile_photos/, outside the static site.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentUser, clean_nid_no, require_roles
from backend.app.members.member_1 import as_utc
from backend.app.members.system_admin import PHOTO_TYPES, _read_upload

router = APIRouter(prefix="/api/v1", tags=["profile"])
CurrentAdmin = Annotated[dict, Depends(require_roles("admin"))]

PHOTO_DIR = Path(__file__).resolve().parents[2] / "uploads" / "profile_photos"
DUPLICATE_KEY = 1062


# ---------------------------------------------------------------------------
# Schema (idempotent; called on startup)
# ---------------------------------------------------------------------------

_USER_COLUMNS = (("photo_file", "VARCHAR(80) NULL"), ("photo_type", "VARCHAR(40) NULL"))


def ensure_profile_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        for column, definition in _USER_COLUMNS:
            cursor.execute("""SELECT COUNT(*) FROM information_schema.columns
                              WHERE table_schema = DATABASE() AND table_name = 'users'
                                AND column_name = %s""", (column,))
            if not cursor.fetchone()[0]:
                # Column names come from the fixed tuple above, never from input.
                cursor.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Reading the profile
# ---------------------------------------------------------------------------


def clean_phone(value: str) -> str:
    phone = " ".join(str(value).split())
    if not 7 <= len(phone) <= 30 or sum(ch.isdigit() for ch in phone) < 7:
        raise ValueError("Enter a valid phone number.")
    if not all(ch.isdigit() or ch in " +-()" for ch in phone):
        raise ValueError("Use digits, spaces and + - ( ) only in the phone number.")
    return phone


def _driver_extras(cursor, user_id: int) -> dict:
    cursor.execute("""SELECT v.id, v.plate, v.vehicle_type, v.approval_status,
                             d.license_no, d.submitted_at
                      FROM vehicles v LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
                      WHERE v.user_id = %s ORDER BY v.created_at, v.id""", (user_id,))
    rows = cursor.fetchall()
    with_papers = [row for row in rows if row["submitted_at"] is not None]
    latest = max(with_papers, key=lambda row: row["submitted_at"], default=None)
    return {
        # Filled in by vehicle registration (licence + papers); empty until then.
        "license_no": latest["license_no"] if latest else None,
        "papers": {"vehicles_with_papers": len(with_papers),
                   "last_submitted_at": as_utc(latest["submitted_at"]) if latest else None},
        "vehicles": [{"id": row["id"], "plate": row["plate"], "vehicle_type": row["vehicle_type"],
                      "status": row["approval_status"],
                      "papers_submitted": row["submitted_at"] is not None} for row in rows],
    }


def _host_extras(cursor, user_id: int) -> dict:
    cursor.execute("""SELECT s.id, s.code, a.name AS area, s.road_no, s.building_name,
                             s.floor, s.slot_type, s.status, s.hourly_rate
                      FROM slots s JOIN parking_areas a ON a.id = s.area_id
                      WHERE s.host_id = %s ORDER BY a.name, s.code""", (user_id,))
    slots = [dict(row) for row in cursor.fetchall()]
    for slot in slots:  # DECIMAL -> number in the JSON
        if slot["hourly_rate"] is not None:
            slot["hourly_rate"] = float(slot["hourly_rate"])
    return {"slots": slots}


def _attendant_extras(cursor, user_id: int) -> dict:
    cursor.execute("""SELECT a.nid_no, a.address, a.shift, h.full_name AS host_name, h.phone AS host_phone
                      FROM attendants a JOIN users h ON h.id = a.host_id WHERE a.user_id = %s""", (user_id,))
    row = cursor.fetchone() or {}
    return {key: row.get(key) for key in ("nid_no", "address", "shift", "host_name", "host_phone")}


ATTENDANT_READ_ONLY = "Only your host can change an attendant's profile."


def _not_attendant(user: dict) -> None:
    if user["role"] == "attendant":
        raise HTTPException(status_code=403, detail=ATTENDANT_READ_ONLY)


def load_profile(cursor, user_id: int) -> dict:
    cursor.execute("""SELECT id, full_name, email, phone, nid_no, account_role AS role,
                             is_active, created_at, photo_file
                      FROM users WHERE id = %s""", (user_id,))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found.")
    profile = {"id": row["id"], "full_name": row["full_name"], "email": row["email"],
               "phone": row["phone"], "nid_no": row["nid_no"], "role": row["role"],
               "is_active": bool(row["is_active"]), "created_at": as_utc(row["created_at"]),
               "has_photo": row["photo_file"] is not None}
    if row["role"] == "driver":
        profile["driver"] = _driver_extras(cursor, user_id)
    elif row["role"] == "host":
        profile["host"] = _host_extras(cursor, user_id)
    elif row["role"] == "attendant":  # sign-in is by phone; the placeholder email is not shown
        profile["attendant"] = _attendant_extras(cursor, user_id)
        profile["email"] = None
    return profile


@router.get("/profile")
def my_profile(user: CurrentUser) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        return {"profile": load_profile(cursor, user["id"])}
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Editing name / phone / NID
# ---------------------------------------------------------------------------


class ProfileUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=7, max_length=30)
    nid_no: str | None = Field(default=None, max_length=40)

    @field_validator("full_name")
    @classmethod
    def _name(cls, value: str) -> str:
        name = " ".join(value.split())
        if len(name) < 2:
            raise ValueError("Enter your full name.")
        return name

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        return clean_phone(value)

    @field_validator("nid_no")
    @classmethod
    def _nid(cls, value: str | None) -> str | None:
        return clean_nid_no(value) if value and value.strip() else None


@router.put("/profile")
def update_profile(payload: ProfileUpdate, user: CurrentUser) -> dict:
    _not_attendant(user)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT nid_no FROM users WHERE id = %s FOR UPDATE", (user["id"],))
        current = cursor.fetchone()
        if payload.nid_no is None and current and current["nid_no"]:
            raise HTTPException(status_code=422, detail="NID number cannot be removed. Enter a valid NID.")
        if payload.nid_no:
            cursor.execute("SELECT id FROM users WHERE nid_no = %s AND id <> %s",
                           (payload.nid_no, user["id"]))
            if cursor.fetchone():
                raise HTTPException(status_code=409, detail="Another account already uses this NID number.")
        try:
            cursor.execute("""UPDATE users SET full_name = %s, phone = %s, nid_no = %s
                              WHERE id = %s""",
                           (payload.full_name, payload.phone, payload.nid_no, user["id"]))
        except Exception as exc:
            if getattr(exc, "errno", None) == DUPLICATE_KEY:
                raise HTTPException(status_code=409,
                                    detail="Another account already uses this NID number.") from exc
            raise
        db.commit()
        return {"profile": load_profile(cursor, user["id"])}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Profile picture
# ---------------------------------------------------------------------------


def _remove_photo_file(name: str | None) -> None:
    if name:
        try:
            (PHOTO_DIR / name).unlink(missing_ok=True)
        except OSError:
            pass


def _photo_response(user_id: int) -> FileResponse:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT photo_file, photo_type FROM users WHERE id = %s", (user_id,))
        row = cursor.fetchone()
    finally:
        cursor.close()
        db.close()
    if not row or not row["photo_file"]:
        raise HTTPException(status_code=404, detail="No profile picture.")
    path = (PHOTO_DIR / row["photo_file"]).resolve()
    if path.parent != PHOTO_DIR.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="No profile picture.")
    return FileResponse(path, media_type=row["photo_type"],
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/profile/photo")
async def upload_photo(user: CurrentUser, photo: Annotated[UploadFile, File()]) -> dict:
    _not_attendant(user)
    data, extension, media_type = await _read_upload(photo, "profile picture", PHOTO_TYPES)
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{extension}"
    (PHOTO_DIR / name).write_bytes(data)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT photo_file FROM users WHERE id = %s FOR UPDATE", (user["id"],))
        old = cursor.fetchone()["photo_file"]
        cursor.execute("UPDATE users SET photo_file = %s, photo_type = %s WHERE id = %s",
                       (name, media_type, user["id"]))
        db.commit()
    except Exception:
        db.rollback()
        _remove_photo_file(name)
        raise
    finally:
        cursor.close()
        db.close()
    _remove_photo_file(old)
    return {"has_photo": True, "updated_at": as_utc(utcnow())}


@router.get("/profile/photo")
def my_photo(user: CurrentUser) -> FileResponse:
    return _photo_response(user["id"])


@router.delete("/profile/photo", status_code=204)
def delete_photo(user: CurrentUser) -> Response:
    _not_attendant(user)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT photo_file FROM users WHERE id = %s FOR UPDATE", (user["id"],))
        old = cursor.fetchone()["photo_file"]
        cursor.execute("UPDATE users SET photo_file = NULL, photo_type = NULL WHERE id = %s",
                       (user["id"],))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()
    _remove_photo_file(old)
    return Response(status_code=204)


@router.get("/admin/users/{user_id}/photo")
def user_photo_for_admin(user_id: int, _: CurrentAdmin) -> FileResponse:
    return _photo_response(user_id)
