"""System admin: vehicle approval and the user directory.

Driver side (signed-in driver)
    POST   /api/v1/vehicle-requests         send a vehicle for approval (plate, type,
                                            driving licence no, driver photo, vehicle papers)
                                            This is the only way to register a vehicle.
    PUT    /api/v1/vehicle-requests/{id}    edit a vehicle (pending, rejected or approved);
                                            it goes (back) to the admin as pending
    GET    /api/v1/vehicle-requests/mine    my requests that are pending or rejected
    DELETE /api/v1/vehicle-requests/{id}    withdraw a pending or rejected request

Admin side (role "admin")
    GET    /api/v1/admin/vehicle-requests            requests, filtered by status
    POST   /api/v1/admin/vehicle-requests/{id}/approve
    POST   /api/v1/admin/vehicle-requests/{id}/reject   (a reason is required)
    GET    /api/v1/admin/vehicle-requests/{id}/files/{photo|papers}
    GET    /api/v1/admin/users                       every driver, host and attendant
    GET    /api/v1/admin/users/{id}                  one user with their vehicles and papers

A vehicle row now has approval_status: pending -> approved | rejected. Only
approved vehicles appear under "My vehicles" and can be booked (Member 1 and
Member 3 check this). Vehicles that existed before this feature are approved.
The admin can only approve a vehicle whose licence no, photo and papers are
all on file. Editing an approved vehicle makes it pending again, so it cannot
be booked until the admin approves the change.

Uploaded files are kept in the database (table vehicle_file_parts, split into
256 KB parts so any MySQL/TiDB packet limit is fine), so every server that uses
the shared database can show and approve them. Files sent before that were saved
in backend/uploads/vehicle_documents/ on the computer that received them; they
are copied into the database when that computer's server starts, and are still
read from disk as a fallback. Files are only readable through the admin endpoint
above. Password hashes are never returned.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentDriver, require_roles
from backend.app.members.member_1 import _upcoming_counts, as_utc, clean_plate, plate_key
from backend.app.members.member_3 import SlotType

requests_router = APIRouter(prefix="/api/v1/vehicle-requests", tags=["vehicle approval"])
admin_router = APIRouter(prefix="/api/v1/admin", tags=["system admin"])

CurrentAdmin = Annotated[dict, Depends(require_roles("admin"))]

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads" / "vehicle_documents"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
FILE_PART_BYTES = 256 * 1024
FILE_KINDS = ("photo", "papers")
DUPLICATE_KEY = 1062

# File signatures we accept; the extension and stored type come from the bytes,
# never from the browser's claimed content type or file name.
_SIGNATURES = (
    (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", ".png", "image/png"),
    (b"%PDF-", ".pdf", "application/pdf"),
)
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp"}
PAPERS_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}


# ---------------------------------------------------------------------------
# Schema (idempotent; called on startup after Member 1's vehicles table exists)
# ---------------------------------------------------------------------------

_VEHICLE_COLUMNS = (
    ("approval_status", "VARCHAR(10) NOT NULL DEFAULT 'approved'"),
    ("review_note", "VARCHAR(255) NULL"),
    ("reviewed_at", "DATETIME NULL"),
    ("reviewed_by", "INT NULL"),
)


def ensure_admin_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        for column, definition in _VEHICLE_COLUMNS:
            cursor.execute("""SELECT COUNT(*) FROM information_schema.columns
                              WHERE table_schema = DATABASE() AND table_name = 'vehicles'
                                AND column_name = %s""", (column,))
            if not cursor.fetchone()[0]:
                # Column names come from the fixed tuple above, never from input.
                cursor.execute(f"ALTER TABLE vehicles ADD COLUMN {column} {definition}")
        cursor.execute("""CREATE TABLE IF NOT EXISTS vehicle_documents (
            vehicle_id INT PRIMARY KEY, license_no VARCHAR(30) NOT NULL,
            photo_file VARCHAR(80) NOT NULL, photo_type VARCHAR(40) NOT NULL,
            papers_file VARCHAR(80) NOT NULL, papers_type VARCHAR(40) NOT NULL,
            submitted_at DATETIME NOT NULL,
            FOREIGN KEY (vehicle_id) REFERENCES vehicles(id) ON DELETE CASCADE)""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS vehicle_file_parts (
            vehicle_id INT NOT NULL, kind VARCHAR(10) NOT NULL, part SMALLINT NOT NULL,
            data MEDIUMBLOB NOT NULL,
            PRIMARY KEY (vehicle_id, kind, part),
            FOREIGN KEY (vehicle_id) REFERENCES vehicles(id) ON DELETE CASCADE)""")
        db.commit()
        _copy_disk_files_to_db(db, cursor)
    finally:
        cursor.close()
        db.close()


def _copy_disk_files_to_db(db, cursor) -> None:
    """Move documents that were saved on this computer's disk into the database,
    so admins on other computers can see and approve them."""
    cursor.execute("SELECT DISTINCT vehicle_id, kind FROM vehicle_file_parts")
    stored = set(cursor.fetchall())
    cursor.execute("SELECT vehicle_id, photo_file, papers_file FROM vehicle_documents")
    for vehicle_id, photo_name, papers_name in cursor.fetchall():
        for kind, name in (("photo", photo_name), ("papers", papers_name)):
            path = _disk_file(name)
            if (vehicle_id, kind) in stored or path is None:
                continue
            _store_file(cursor, vehicle_id, kind, path.read_bytes())
            db.commit()


# ---------------------------------------------------------------------------
# Pure helpers (unit tested)
# ---------------------------------------------------------------------------


def clean_license(raw: str) -> str:
    """Driving licence number: upper case, 5-30 letters/digits, '-' or '/' allowed."""
    value = "".join(str(raw).upper().split())
    if not 5 <= len(value) <= 30 or not all(ch.isascii() and (ch.isalnum() or ch in "-/")
                                            for ch in value):
        raise ValueError("Enter a valid driving licence number (5-30 letters and digits).")
    if sum(ch.isdigit() for ch in value) < 3:
        raise ValueError("Enter a valid driving licence number (5-30 letters and digits).")
    return value


def required_uploads(has_documents: bool, identity_changed: bool) -> set[str]:
    """Files an edit must include. A vehicle without documents (e.g. one added
    before approvals existed) needs both; a new plate or type needs new papers,
    because the old papers are for a different vehicle."""
    if not has_documents:
        return {"driver_photo", "papers"}
    return {"papers"} if identity_changed else set()


def split_parts(data: bytes, size: int = FILE_PART_BYTES) -> list[bytes]:
    """A file cut into database rows of at most `size` bytes, in order."""
    return [data[start:start + size] for start in range(0, len(data), size)] or [b""]


def sniff_file_type(head: bytes) -> tuple[str, str] | None:
    """(extension, media type) from the file's first bytes, or None if not allowed."""
    for signature, extension, media_type in _SIGNATURES:
        if head.startswith(signature):
            return extension, media_type
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp", "image/webp"
    return None


# ---------------------------------------------------------------------------
# Upload handling
# ---------------------------------------------------------------------------


async def _read_upload(upload: UploadFile, label: str, allowed: set[str]) -> tuple[bytes, str, str]:
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail=f"Attach the {label}.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"The {label} must be 5 MB or smaller.")
    sniffed = sniff_file_type(data[:16])
    if sniffed is None or sniffed[1] not in allowed:
        kinds = "JPG, PNG or WEBP" if "application/pdf" not in allowed else "JPG, PNG, WEBP or PDF"
        raise HTTPException(status_code=415, detail=f"The {label} must be a {kinds} file.")
    return data, sniffed[0], sniffed[1]


def _new_name(extension: str) -> str:
    return f"{uuid.uuid4().hex}{extension}"


def _store_file(cursor, vehicle_id: int, kind: str, data: bytes) -> None:
    """Save (or replace) a vehicle's photo or papers in the database."""
    cursor.execute("DELETE FROM vehicle_file_parts WHERE vehicle_id = %s AND kind = %s",
                   (vehicle_id, kind))
    for number, chunk in enumerate(split_parts(data)):
        cursor.execute("""INSERT INTO vehicle_file_parts (vehicle_id, kind, part, data)
                          VALUES (%s, %s, %s, %s)""", (vehicle_id, kind, number, chunk))


def _stored_kinds(cursor, vehicle_id: int, names: dict[str, str | None]) -> set[str]:
    """Which of photo/papers this vehicle has, in the database or (older files) on disk."""
    cursor.execute("SELECT DISTINCT kind FROM vehicle_file_parts WHERE vehicle_id = %s", (vehicle_id,))
    kinds = {row["kind"] if isinstance(row, dict) else row[0] for row in cursor.fetchall()}
    return kinds | {kind for kind, name in names.items() if _disk_file(name)}


def _load_file(cursor, vehicle_id: int, kind: str, name: str | None) -> bytes | None:
    cursor.execute("""SELECT data FROM vehicle_file_parts WHERE vehicle_id = %s AND kind = %s
                      ORDER BY part""", (vehicle_id, kind))
    rows = cursor.fetchall()
    if rows:
        return b"".join(bytes(row["data"] if isinstance(row, dict) else row[0]) for row in rows)
    path = _disk_file(name)
    return path.read_bytes() if path else None


def _disk_file(name: str | None) -> Path | None:
    """An older upload kept on this computer's disk, if it is here."""
    if not name:
        return None
    path = (UPLOAD_DIR / name).resolve()
    return path if path.parent == UPLOAD_DIR.resolve() and path.is_file() else None


def _remove_files(*names: str | None) -> None:
    """Delete older uploads from disk once the database no longer needs them."""
    for name in names:
        path = _disk_file(name)
        if path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Driver: send / view / withdraw requests
# ---------------------------------------------------------------------------


class VehicleRequestOut(BaseModel):
    id: int
    plate: str
    vehicle_type: str
    status: str
    license_no: str | None = None
    review_note: str | None = None
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None


def _request_out(row: dict) -> VehicleRequestOut:
    return VehicleRequestOut(
        id=row["id"], plate=row["plate"], vehicle_type=row["vehicle_type"],
        status=row["approval_status"], license_no=row.get("license_no"),
        review_note=row.get("review_note"),
        submitted_at=as_utc(row.get("submitted_at") or row.get("created_at")),
        reviewed_at=as_utc(row.get("reviewed_at")),
    )


@requests_router.post("", response_model=VehicleRequestOut, status_code=201)
async def send_vehicle_request(
    user: CurrentDriver,
    plate: Annotated[str, Form()],
    vehicle_type: Annotated[SlotType, Form()],
    license_no: Annotated[str, Form()],
    driver_photo: Annotated[UploadFile, File()],
    papers: Annotated[UploadFile, File()],
) -> VehicleRequestOut:
    try:
        plate = clean_plate(plate)
        license_no = clean_license(license_no)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    photo = await _read_upload(driver_photo, "driver photo", PHOTO_TYPES)
    paper = await _read_upload(papers, "vehicle papers", PAPERS_TYPES)
    key = plate_key(plate)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    old_files: tuple[str | None, str | None] = (None, None)
    try:
        cursor.execute("""SELECT v.id, v.user_id, v.approval_status, d.photo_file, d.papers_file
                          FROM vehicles v LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
                          WHERE v.plate_key = %s FOR UPDATE""", (key,))
        existing = cursor.fetchone()
        if existing and existing["user_id"] != user["id"]:
            raise HTTPException(status_code=409,
                                detail="This plate number is already registered to another account.")
        if existing and existing["approval_status"] == "approved":
            raise HTTPException(status_code=409, detail="You have already registered this vehicle.")
        if existing and existing["approval_status"] == "pending":
            raise HTTPException(status_code=409, detail=(
                "This vehicle is already waiting for the admin's approval. "
                "Use Edit on that request if you need to change it."))

        new_files = [_new_name(photo[1]), _new_name(paper[1])]
        now = utcnow()
        if existing:  # a rejected request for this plate: send it again with new papers
            vehicle_id = existing["id"]
            old_files = (existing["photo_file"], existing["papers_file"])
            cursor.execute("""UPDATE vehicles SET plate = %s, vehicle_type = %s,
                                  approval_status = 'pending', review_note = NULL,
                                  reviewed_at = NULL, reviewed_by = NULL, updated_at = %s
                              WHERE id = %s""", (plate, vehicle_type.value, now, vehicle_id))
            cursor.execute("DELETE FROM vehicle_documents WHERE vehicle_id = %s", (vehicle_id,))
        else:
            try:
                cursor.execute("""INSERT INTO vehicles
                                  (user_id, plate, plate_key, vehicle_type, approval_status,
                                   created_at, updated_at)
                                  VALUES (%s, %s, %s, %s, 'pending', %s, %s)""",
                               (user["id"], plate, key, vehicle_type.value, now, now))
            except Exception as exc:  # the same plate sent twice at once
                if getattr(exc, "errno", None) == DUPLICATE_KEY:
                    raise HTTPException(status_code=409,
                                        detail="This plate number is already registered.") from exc
                raise
            vehicle_id = cursor.lastrowid
        cursor.execute("""INSERT INTO vehicle_documents
                          (vehicle_id, license_no, photo_file, photo_type,
                           papers_file, papers_type, submitted_at)
                          VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                       (vehicle_id, license_no, new_files[0], photo[2], new_files[1], paper[2], now))
        _store_file(cursor, vehicle_id, "photo", photo[0])
        _store_file(cursor, vehicle_id, "papers", paper[0])
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()
    _remove_files(*old_files)
    return VehicleRequestOut(id=vehicle_id, plate=plate, vehicle_type=vehicle_type.value,
                             status="pending", license_no=license_no, submitted_at=as_utc(now))


@requests_router.put("/{vehicle_id}", response_model=VehicleRequestOut)
async def edit_vehicle_request(
    vehicle_id: int,
    user: CurrentDriver,
    plate: Annotated[str, Form()],
    vehicle_type: Annotated[SlotType, Form()],
    license_no: Annotated[str, Form()],
    driver_photo: Annotated[UploadFile | None, File()] = None,
    papers: Annotated[UploadFile | None, File()] = None,
) -> VehicleRequestOut:
    """Edit a vehicle. Whatever its status, it is sent (back) to the admin as
    pending: a waiting request is simply updated, an approved vehicle cannot be
    booked again until the admin approves the change."""
    try:
        plate = clean_plate(plate)
        license_no = clean_license(license_no)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    photo = await _read_upload(driver_photo, "driver photo", PHOTO_TYPES) if driver_photo and driver_photo.filename else None
    paper = await _read_upload(papers, "vehicle papers", PAPERS_TYPES) if papers and papers.filename else None
    key = plate_key(plate)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    new_files: dict[str, str] = {}
    replaced: list[str | None] = []
    try:
        cursor.execute("""SELECT v.id, v.plate_key, v.vehicle_type, v.approval_status,
                                 d.vehicle_id AS has_documents, d.license_no,
                                 d.photo_file, d.papers_file
                          FROM vehicles v LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
                          WHERE v.id = %s AND v.user_id = %s FOR UPDATE""", (vehicle_id, user["id"]))
        vehicle = cursor.fetchone()
        if vehicle is None:
            raise HTTPException(status_code=404, detail="Vehicle not found.")
        if vehicle["approval_status"] == "approved" and _upcoming_counts(cursor, user["id"]).get(vehicle["plate_key"], 0):
            raise HTTPException(status_code=409, detail=(
                "This vehicle has upcoming bookings, so it cannot be edited now. "
                "Cancel or finish those bookings first."))

        identity_changed = key != vehicle["plate_key"] or vehicle_type.value != vehicle["vehicle_type"]
        has_documents = vehicle["has_documents"] is not None
        sent = {"driver_photo": photo is not None, "papers": paper is not None}
        missing = [name for name in sorted(required_uploads(has_documents, identity_changed)) if not sent[name]]
        if missing:
            labels = {"driver_photo": "your photo", "papers": "the vehicle's papers"}
            reason = ("A new plate number or type needs new papers." if has_documents
                      else "This vehicle has no documents on file yet.")
            raise HTTPException(status_code=422, detail=(
                f"{reason} Attach {' and '.join(labels[name] for name in missing)}."))
        if not identity_changed and not photo and not paper and license_no == vehicle["license_no"]:
            raise HTTPException(status_code=422, detail="Nothing was changed.")

        if key != vehicle["plate_key"]:
            cursor.execute("SELECT user_id FROM vehicles WHERE plate_key = %s AND id <> %s", (key, vehicle_id))
            clash = cursor.fetchone()
            if clash:
                raise HTTPException(status_code=409, detail=(
                    "You have already registered this vehicle." if clash["user_id"] == user["id"]
                    else "This plate number is already registered to another account."))

        if photo:
            new_files["photo"] = _new_name(photo[1])
            replaced.append(vehicle["photo_file"])
        if paper:
            new_files["papers"] = _new_name(paper[1])
            replaced.append(vehicle["papers_file"])
        now = utcnow()
        try:
            cursor.execute("""UPDATE vehicles SET plate = %s, plate_key = %s, vehicle_type = %s,
                                  approval_status = 'pending', review_note = NULL,
                                  reviewed_at = NULL, reviewed_by = NULL, updated_at = %s
                              WHERE id = %s""", (plate, key, vehicle_type.value, now, vehicle_id))
        except Exception as exc:  # the same plate saved twice at once
            if getattr(exc, "errno", None) == DUPLICATE_KEY:
                raise HTTPException(status_code=409,
                                    detail="This plate number is already registered.") from exc
            raise
        if has_documents:
            cursor.execute("""UPDATE vehicle_documents SET license_no = %s,
                                  photo_file = COALESCE(%s, photo_file), photo_type = COALESCE(%s, photo_type),
                                  papers_file = COALESCE(%s, papers_file), papers_type = COALESCE(%s, papers_type),
                                  submitted_at = %s
                              WHERE vehicle_id = %s""",
                           (license_no, new_files.get("photo"), photo[2] if photo else None,
                            new_files.get("papers"), paper[2] if paper else None, now, vehicle_id))
        else:
            cursor.execute("""INSERT INTO vehicle_documents
                              (vehicle_id, license_no, photo_file, photo_type,
                               papers_file, papers_type, submitted_at)
                              VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                           (vehicle_id, license_no, new_files["photo"], photo[2],
                            new_files["papers"], paper[2], now))
        if photo:
            _store_file(cursor, vehicle_id, "photo", photo[0])
        if paper:
            _store_file(cursor, vehicle_id, "papers", paper[0])
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()
    _remove_files(*replaced)
    return VehicleRequestOut(id=vehicle_id, plate=plate, vehicle_type=vehicle_type.value,
                             status="pending", license_no=license_no, submitted_at=as_utc(now))


@requests_router.get("/mine")
def my_vehicle_requests(user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT v.id, v.plate, v.vehicle_type, v.approval_status, v.review_note,
                                 v.reviewed_at, v.created_at, d.license_no, d.submitted_at
                          FROM vehicles v LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
                          WHERE v.user_id = %s AND v.approval_status IN ('pending', 'rejected')
                          ORDER BY v.updated_at DESC, v.id DESC""", (user["id"],))
        return {"requests": [_request_out(row) for row in cursor.fetchall()]}
    finally:
        cursor.close()
        db.close()


@requests_router.delete("/{vehicle_id}", status_code=204)
def withdraw_vehicle_request(vehicle_id: int, user: CurrentDriver) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT v.approval_status, d.photo_file, d.papers_file
                          FROM vehicles v LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
                          WHERE v.id = %s AND v.user_id = %s FOR UPDATE""", (vehicle_id, user["id"]))
        row = cursor.fetchone()
        if row is None or row["approval_status"] == "approved":
            raise HTTPException(status_code=404, detail="Request not found.")
        cursor.execute("DELETE FROM vehicle_file_parts WHERE vehicle_id = %s", (vehicle_id,))
        cursor.execute("DELETE FROM vehicles WHERE id = %s", (vehicle_id,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()
    _remove_files(row["photo_file"], row["papers_file"])
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Admin: review vehicle requests
# ---------------------------------------------------------------------------

_REQUEST_SELECT = """
    SELECT v.id, v.plate, v.vehicle_type, v.approval_status, v.review_note, v.reviewed_at,
           v.created_at, d.license_no, d.submitted_at, d.photo_file IS NOT NULL AS has_documents,
           u.id AS driver_id, u.full_name, u.email, u.phone, u.nid_no,
           r.full_name AS reviewer
    FROM vehicles v
    JOIN users u ON u.id = v.user_id
    LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
    LEFT JOIN users r ON r.id = v.reviewed_by
"""


def _admin_request(row: dict) -> dict:
    out = _request_out(row).model_dump()
    out["has_documents"] = bool(row["has_documents"])
    out["reviewed_by"] = row.get("reviewer")
    out["driver"] = {"id": row["driver_id"], "full_name": row["full_name"], "email": row["email"],
                     "phone": row["phone"], "nid_no": row["nid_no"]}
    return out


@admin_router.get("/vehicle-requests")
def list_vehicle_requests(
    _: CurrentAdmin,
    status: Literal["pending", "approved", "rejected", "all"] = "pending",
) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        where, params = ("", ()) if status == "all" else (" WHERE v.approval_status = %s", (status,))
        cursor.execute(_REQUEST_SELECT + where +
                       " ORDER BY COALESCE(d.submitted_at, v.created_at) DESC, v.id DESC", params)
        rows = [_admin_request(row) for row in cursor.fetchall()]
        cursor.execute("SELECT approval_status, COUNT(*) AS n FROM vehicles GROUP BY approval_status")
        counts = {row["approval_status"]: int(row["n"]) for row in cursor.fetchall()}
        return {"requests": rows, "counts": {k: counts.get(k, 0)
                                             for k in ("pending", "approved", "rejected")}}
    finally:
        cursor.close()
        db.close()


class RejectIn(BaseModel):
    note: str = Field(min_length=3, max_length=255)


def _review(vehicle_id: int, admin: dict, status: str, note: str | None) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT approval_status FROM vehicles WHERE id = %s FOR UPDATE", (vehicle_id,))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Vehicle request not found.")
        if row["approval_status"] != "pending":
            raise HTTPException(status_code=409,
                                detail=f"This request was already {row['approval_status']}.")
        if status == "approved":
            # A vehicle is registered only with all its documents present.
            cursor.execute("""SELECT license_no, photo_file, papers_file FROM vehicle_documents
                              WHERE vehicle_id = %s""", (vehicle_id,))
            docs = cursor.fetchone()
            if docs is None or not docs["license_no"] or _stored_kinds(
                    cursor, vehicle_id,
                    {kind: docs[f"{kind}_file"] for kind in FILE_KINDS}) != set(FILE_KINDS):
                raise HTTPException(status_code=409, detail=(
                    "This vehicle cannot be approved: its driving licence no, photo or papers "
                    "are missing. Reject it and ask the driver to send them."))
        now = utcnow()
        cursor.execute("""UPDATE vehicles SET approval_status = %s, review_note = %s,
                              reviewed_at = %s, reviewed_by = %s, updated_at = %s
                          WHERE id = %s""", (status, note, now, admin["id"], now, vehicle_id))
        db.commit()
        cursor.execute(_REQUEST_SELECT + " WHERE v.id = %s", (vehicle_id,))
        return _admin_request(cursor.fetchone())
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@admin_router.post("/vehicle-requests/{vehicle_id}/approve")
def approve_vehicle(vehicle_id: int, admin: CurrentAdmin) -> dict:
    return _review(vehicle_id, admin, "approved", None)


@admin_router.post("/vehicle-requests/{vehicle_id}/reject")
def reject_vehicle(vehicle_id: int, payload: RejectIn, admin: CurrentAdmin) -> dict:
    return _review(vehicle_id, admin, "rejected", payload.note.strip())


@admin_router.get("/vehicle-requests/{vehicle_id}/files/{kind}")
def vehicle_request_file(vehicle_id: int, kind: Literal["photo", "papers"],
                         _: CurrentAdmin) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT photo_file, photo_type, papers_file, papers_type
                          FROM vehicle_documents WHERE vehicle_id = %s""", (vehicle_id,))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="No documents for this vehicle.")
        name, media_type = row[f"{kind}_file"], row[f"{kind}_type"]
        data = _load_file(cursor, vehicle_id, kind, name)
    finally:
        cursor.close()
        db.close()
    if data is None:
        raise HTTPException(status_code=404, detail="File not found.")
    return Response(content=data, media_type=media_type,
                    headers={"Cache-Control": "private, no-store",
                             "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": f'inline; filename="{kind}{os.path.splitext(name)[1]}"'})


# ---------------------------------------------------------------------------
# Admin: user directory (drivers, hosts, attendants)
# ---------------------------------------------------------------------------

_USER_FIELDS = "u.id, u.full_name, u.email, u.phone, u.nid_no, u.account_role AS role, u.is_active, u.created_at"


def _user_out(row: dict) -> dict:
    return {"id": row["id"], "full_name": row["full_name"], "email": row["email"],
            "phone": row["phone"], "nid_no": row["nid_no"], "role": row["role"],
            "is_active": bool(row["is_active"]), "created_at": as_utc(row["created_at"])}


@admin_router.get("/users")
def list_users(
    _: CurrentAdmin,
    role: Literal["all", "driver", "host", "attendant", "admin"] = "all",
    q: Annotated[str, Query(max_length=100)] = "",
) -> dict:
    clauses, params = [], []
    if role != "all":
        clauses.append("u.account_role = %s")
        params.append(role)
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(u.full_name LIKE %s OR u.email LIKE %s OR u.phone LIKE %s OR u.nid_no LIKE %s)")
        params += [like, like, like, like]
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(f"""SELECT {_USER_FIELDS},
                                  SUM(v.approval_status = 'approved') AS approved_vehicles,
                                  SUM(v.approval_status = 'pending') AS pending_vehicles
                           FROM users u LEFT JOIN vehicles v ON v.user_id = u.id{where}
                           GROUP BY u.id ORDER BY u.account_role, u.full_name, u.id""", params)
        users = []
        for row in cursor.fetchall():
            item = _user_out(row)
            item["approved_vehicles"] = int(row["approved_vehicles"] or 0)
            item["pending_vehicles"] = int(row["pending_vehicles"] or 0)
            users.append(item)
        cursor.execute("SELECT account_role, COUNT(*) AS n FROM users GROUP BY account_role")
        counts = {row["account_role"]: int(row["n"]) for row in cursor.fetchall()}
        return {"users": users, "counts": counts}
    finally:
        cursor.close()
        db.close()


@admin_router.get("/users/{user_id}")
def user_detail(user_id: int, _: CurrentAdmin) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(f"SELECT {_USER_FIELDS} FROM users u WHERE u.id = %s", (user_id,))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="User not found.")
        user = _user_out(row)
        cursor.execute("SELECT photo_file IS NOT NULL AS has_photo FROM users WHERE id = %s", (user_id,))
        user["has_photo"] = bool(cursor.fetchone()["has_photo"])
        cursor.execute(_REQUEST_SELECT + " WHERE v.user_id = %s ORDER BY v.created_at, v.id",
                       (user_id,))
        user["vehicles"] = [_admin_request(item) for item in cursor.fetchall()]
        return {"user": user}
    finally:
        cursor.close()
        db.close()
