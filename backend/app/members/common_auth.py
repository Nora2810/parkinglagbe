"""Shared registration, login, logout, and current-user endpoints."""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, field_validator

from backend.app.database import (
    create_user, get_db, get_session_user, get_user_by_email, get_user_by_nid,
    revoke_auth_session, store_auth_session, utcnow,
)
from backend.app.security import hash_password, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])
SESSION_COOKIE = "parkinglagbe_session"
SESSION_TTL = timedelta(hours=12)


def clean_nid_no(value: str) -> str:
    """Bangladesh NIDs are 10 (smart card), 13 or 17 digits; spaces/dashes are dropped."""
    digits = re.sub(r"[\s-]", "", value)
    if not digits.isdigit() or len(digits) not in (10, 13, 17):
        raise ValueError("NID number must be 10, 13 or 17 digits.")
    return digits


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=30)
    nid_no: str = Field(min_length=10, max_length=40)
    password: str = Field(min_length=10, max_length=72)
    # Self sign-up is limited to drivers and hosts; attendants/admins are never self-created.
    role: Literal["driver", "host"] = "driver"

    @field_validator("nid_no")
    @classmethod
    def clean_nid(cls, value: str) -> str:
        return clean_nid_no(value)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


def public_user(user: dict) -> dict:
    keys = ("id", "full_name", "email", "phone", "role")
    return {key: user[key] for key in keys if key in user and user[key] is not None}


def _new_session(db, response: Response, user_id: int, request: Request) -> None:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    store_auth_session(db, token_hash, user_id, utcnow() + SESSION_TTL)
    response.set_cookie(
        SESSION_COOKIE, raw_token, max_age=int(SESSION_TTL.total_seconds()),
        httponly=True, secure=request.url.scheme == "https", samesite="lax", path="/",
    )


def get_current_user(request: Request) -> dict:
    raw_token = request.cookies.get(SESSION_COOKIE)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    db = get_db()
    try:
        user = get_session_user(db, token_hash)
        if not user or not user["is_active"]:
            raise HTTPException(status_code=401, detail="Your session is no longer active. Sign in again.")
        return user
    finally:
        db.close()


def require_roles(*roles: str):
    def dependency(user: Annotated[dict, Depends(get_current_user)]) -> dict:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="Your account does not have access to this feature.")
        return user
    return dependency


CurrentUser = Annotated[dict, Depends(get_current_user)]
CurrentDriver = Annotated[dict, Depends(require_roles("driver"))]
# A signed-in host (moved here from member_2.py: every host feature uses it).
CurrentHost = Annotated[dict, Depends(require_roles("host"))]


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, request: Request, response: Response) -> dict:
    encoded_password = payload.password.encode("utf-8")
    if len(encoded_password) > 72:
        raise HTTPException(status_code=422, detail="Password must be at most 72 UTF-8 bytes.")
    full_name = payload.full_name.strip()
    phone = payload.phone.strip()
    if len(full_name) < 2 or len(phone) < 7:
        raise HTTPException(status_code=422, detail="Enter a valid name and phone number.")
    email = str(payload.email).strip().lower()
    db = get_db()
    try:
        if get_user_by_email(db, email):
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        if get_user_by_nid(db, payload.nid_no):
            raise HTTPException(status_code=409, detail="An account with this NID number already exists.")
        user_id = create_user(
            db, full_name=full_name, email=email,
            phone=phone, password_hash=hash_password(payload.password),
            role=payload.role, nid_no=payload.nid_no,
        )
        user = {"id": user_id, "full_name": full_name, "email": email,
                "phone": phone, "role": payload.role}
        _new_session(db, response, user_id, request)
        db.commit()
        return {"user": user}
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        # Duplicate email races are caught by the unique index too.
        if getattr(exc, "errno", None) == 1062:
            what = "NID number" if "nid" in str(exc).lower() else "email"
            raise HTTPException(status_code=409, detail=f"An account with this {what} already exists.") from exc
        raise
    finally:
        db.close()


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict:
    if len(payload.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    email = str(payload.email).strip().lower()
    db = get_db()
    try:
        user = get_user_by_email(db, email)
        if not user or not user["is_active"] or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Email or password is incorrect.")
        _new_session(db, response, user["id"], request)
        db.commit()
        return {"user": public_user(user)}
    except HTTPException:
        db.rollback()
        raise
    finally:
        db.close()


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    # Build the response here: returning FastAPI's injected Response leaves its
    # status unset, which crashes uvicorn.
    response = Response(status_code=204)
    raw_token = request.cookies.get(SESSION_COOKIE)
    if raw_token:
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        db = get_db()
        try:
            revoke_auth_session(db, token_hash)
            db.commit()
        finally:
            db.close()
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax",
                           secure=request.url.scheme == "https")
    return response


@router.get("/me")
def me(user: CurrentUser) -> dict:
    return {"user": public_user(user)}
