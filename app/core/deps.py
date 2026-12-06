"""Auth helpers shared by every router: JWT creation + "who is logged in".

The token is accepted from EITHER place, so every page of the project works with one login:
  * ``Authorization: Bearer <jwt>``   (Parking History / My Bookings pages)
  * the ``parkinglagbe_session`` cookie (Sign in page, host panel, availability, auto-assign)
"""
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models import Role, User

SESSION_COOKIE = "parkinglagbe_session"

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def create_access_token(user_id: int, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {"sub": str(user_id), "role": role, "exp": expire}
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def set_session_cookie(response, request: Request, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=settings.access_token_expire_minutes * 60,
        httponly=True, secure=request.url.scheme == "https", samesite="lax", path="/",
    )


def get_current_user(
    request: Request,
    bearer: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Sign in to continue.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = bearer or request.cookies.get(SESSION_COOKIE)
    if not token:
        raise unauthorized
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
        user_id = int(payload.get("sub"))
    except (JWTError, TypeError, ValueError):
        raise unauthorized
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    return user


def require_roles(*roles: Role):
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Your account does not have access to this feature.")
        return user
    return dependency


CurrentUser = Annotated[User, Depends(get_current_user)]
CurrentDriver = Annotated[User, Depends(require_roles(Role.driver))]
CurrentHost = Annotated[User, Depends(require_roles(Role.host))]
