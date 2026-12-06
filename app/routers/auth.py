"""Register / login / logout / current user.

Two URL families share the same logic so every page of the project works:
  /api/auth/*      OAuth2 form login (used by Parking History + My Bookings pages, Swagger "Authorize")
  /api/v1/auth/*   JSON login/register (used by the Sign in page, host panel, availability, auto-assign)
Both return a JWT AND set the `parkinglagbe_session` cookie.
"""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import SESSION_COOKIE, CurrentUser, create_access_token, set_session_cookie
from app.core.security import hash_password, verify_password
from app.models import Role, User

router = APIRouter(prefix="/api/auth", tags=["Auth & Host Access"])
v1_router = APIRouter(prefix="/api/v1/auth", tags=["Auth & Host Access"])


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=20)
    password: str = Field(min_length=10, max_length=72)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


def _public(user: User) -> dict:
    return {"id": user.id, "name": user.name, "full_name": user.name, "email": user.email,
            "phone": user.phone, "role": user.role.value}


def _find_user(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.strip().lower()))


def _check_login(db: Session, email: str, password: str) -> User:
    user = _find_user(db, email)
    if (not user or not user.is_active or len(password.encode()) > 72
            or not verify_password(password, user.password_hash)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email or password is incorrect.")
    return user


def _token_response(user: User, request: Request, response: Response) -> dict:
    token = create_access_token(user.id, user.role.value)
    set_session_cookie(response, request, token)
    return {"access_token": token, "token_type": "bearer", "user": _public(user)}


def _register(payload: RegisterRequest, request: Request, response: Response, db: Session) -> dict:
    email = str(payload.email).strip().lower()
    if _find_user(db, email):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = User(name=payload.full_name.strip(), email=email, phone=payload.phone.strip(),
                password_hash=hash_password(payload.password), role=Role.driver)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    db.refresh(user)
    return _token_response(user, request, response)


def _logout(request: Request) -> Response:
    out = Response(status_code=204)
    out.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax",
                      secure=request.url.scheme == "https")
    return out


@router.get("/ping")
def ping():
    return {"module": "auth", "status": "ok"}


# ------------------------------------------------------------------ /api/auth
@router.post("/login")
def login(request: Request, response: Response, form: OAuth2PasswordRequestForm = Depends(),
          db: Session = Depends(get_db)):
    """`username` field = the user's email."""
    return _token_response(_check_login(db, form.username, form.password), request, response)


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    return _register(payload, request, response, db)


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    return _logout(request)


@router.get("/me")
def me(user: CurrentUser):
    return _public(user)


# ------------------------------------------------------------------ /api/v1/auth
@v1_router.post("/login")
def v1_login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    data = _token_response(_check_login(db, str(payload.email), payload.password), request, response)
    return data


@v1_router.post("/register", status_code=201)
def v1_register(payload: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    return _register(payload, request, response, db)


@v1_router.post("/logout", status_code=204)
def v1_logout(request: Request) -> Response:
    return _logout(request)


@v1_router.get("/me")
def v1_me(user: CurrentUser):
    return {"user": _public(user)}
