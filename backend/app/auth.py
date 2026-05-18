"""
auth.py — JWT Authentication with Database-backed User Management
==================================================================

CHANGES FROM BOOTSTRAP VERSION
  [1] Users are now stored in the `users` table (see database.py).
      The single hardcoded admin account is gone. On first startup,
      init_db() seeds one admin from ADMIN_USERNAME/ADMIN_PASSWORD env vars.

  [2] New endpoints:
        POST /api/auth/token           — login → JWT
        POST /api/auth/register        — create new user (admin only)
        POST /api/auth/change-password — change own password
        GET  /api/auth/me              — current user info

  [3] require_user dependency unchanged — all existing routers work as-is.
      Added require_admin for admin-only endpoints (register).

  [4] last_login timestamp updated on every successful login.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt as _bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.models.database import User, get_db

# ── Crypto / router setup ──────────────────────────────────────────────────────
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token")
auth_router   = APIRouter(prefix="/auth", tags=["auth"])


# ── Pydantic models ────────────────────────────────────────────────────────────

class Token(BaseModel):
    access_token: str
    token_type:   str = "bearer"


class TokenData(BaseModel):
    username: Optional[str] = None
    is_admin: bool = False


class UserOut(BaseModel):
    id:         int
    username:   str
    is_active:  bool
    is_admin:   bool
    created_at: datetime
    last_login: Optional[datetime]

    class Config:
        from_attributes = True


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8)
    is_admin: bool = False


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password:     str = Field(..., min_length=8)


# ── Password helpers ───────────────────────────────────────────────────────────

def verify_password(plain: str, hashed: str) -> bool:
    return _bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def hash_password(plain: str) -> str:
    return _bcrypt.hashpw(plain.encode("utf-8"), _bcrypt.gensalt()).decode("utf-8")


# ── JWT helpers ────────────────────────────────────────────────────────────────

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    payload = data.copy()
    expire  = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload.update({"exp": expire})
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


# ── FastAPI dependencies ───────────────────────────────────────────────────────

async def require_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
    db:    Session = Depends(get_db),
) -> TokenData:
    """
    Inject on any endpoint that requires a logged-in user.
    Raises HTTP 401 if the token is missing, expired, or tampered.
    Also sets request.state.user = username so audit_log middleware can read
    the verified identity without re-decoding the JWT (#42).
    """
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload  = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        username = payload.get("sub")
        if not username:
            raise exc
    except JWTError:
        raise exc

    user = db.query(User).filter(User.username == username, User.is_active).first()
    if not user:
        raise exc

    # #42 — Store verified username on request.state so audit_log can read it
    # without performing its own unverified JWT decode.
    request.state.user = username

    return TokenData(username=user.username, is_admin=user.is_admin)


async def require_admin(current: TokenData = Depends(require_user)) -> TokenData:
    """Raise HTTP 403 if the caller is not an admin."""
    if not current.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return current


# ── Endpoints ──────────────────────────────────────────────────────────────────

@auth_router.post("/token", response_model=Token)
async def login(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    db:   Session = Depends(get_db),
):
    """
    Exchange username + password for a JWT bearer token.

    POST /api/auth/token
    Body: form-data  username=...&password=...
    """
    # #100 — Stricter login-specific rate limit: 5 attempts per minute per IP.
    # The global limit (30/min) is too permissive for a brute-force target.
    try:
        from app.middleware.rate_limit import _in_memory as _rl_store
        _client_ip = request.headers.get("X-Forwarded-For", request.client.host or "unknown")
        _client_ip = _client_ip.split(",")[0].strip()
        _login_key = f"login:{_client_ip}"
        _allowed, _retry_after = _rl_store.is_allowed(_login_key, limit=5, window=60.0)
        if not _allowed:
            raise HTTPException(
                status_code=429,
                detail=f"Too many login attempts. Try again in {_retry_after}s.",
                headers={"Retry-After": str(_retry_after)},
            )
    except HTTPException:
        raise
    except Exception:
        pass  # rate-limit store unavailable — allow through rather than blocking legitimate logins

    user: Optional[User] = (
        db.query(User)
          .filter(User.username == form.username, User.is_active)
          .first()
    )

    if not user or not verify_password(form.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Update last-login timestamp
    user.last_login = datetime.now(timezone.utc)
    db.commit()

    token = create_access_token({"sub": user.username, "admin": user.is_admin})
    return Token(access_token=token)


@auth_router.post("/register", response_model=UserOut, status_code=201)
async def register(
    body:    RegisterRequest,
    _admin:  TokenData = Depends(require_admin),
    db:      Session = Depends(get_db),
):
    """
    Create a new user account. Admin only.

    POST /api/auth/register
    Body: {"username": "...", "password": "...", "is_admin": false}
    """
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{body.username}' is already taken",
        )

    user = User(
        username        = body.username,
        hashed_password = hash_password(body.password),
        is_admin        = body.is_admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@auth_router.post("/change-password")
async def change_password(
    body:    ChangePasswordRequest,
    current: TokenData = Depends(require_user),
    db:      Session = Depends(get_db),
):
    """
    Change your own password.

    POST /api/auth/change-password
    Body: {"current_password": "...", "new_password": "..."}
    """
    user: Optional[User] = (
        db.query(User).filter(User.username == current.username).first()
    )
    if not user or not verify_password(body.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    user.hashed_password = hash_password(body.new_password)
    db.commit()
    return {"status": "ok", "message": "Password changed successfully"}


@auth_router.get("/me", response_model=UserOut)
async def me(
    current: TokenData = Depends(require_user),
    db:      Session = Depends(get_db),
):
    """Return info about the currently authenticated user."""
    user = db.query(User).filter(User.username == current.username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@auth_router.post("/refresh", response_model=Token)
async def refresh_token(
    current: TokenData = Depends(require_user),
    db:      Session = Depends(get_db),
):
    """
    Silently issue a fresh JWT for the currently authenticated user.

    Called by the frontend ~5 minutes before the token expires so that
    long-running queries are never interrupted by a 401.

    POST /api/auth/refresh
    Authorization: Bearer <current-valid-token>
    """
    user = db.query(User).filter(User.username == current.username, User.is_active).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer active",
        )
    token = create_access_token({"sub": user.username, "admin": user.is_admin})
    return Token(access_token=token)