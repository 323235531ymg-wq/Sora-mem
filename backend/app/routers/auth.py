from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, get_request_token
from app.auth.security import (
    clear_session_cookie,
    hash_password,
    hash_token,
    new_session_token,
    normalize_email,
    session_expires_at,
    set_session_cookie,
    verify_password,
)
from app.config import settings
from app.database import get_db
from app.models.auth import AuthSession, LoginAttempt, User


router = APIRouter(prefix="/auth", tags=["auth"])

# 用于登录时序抹平：邮箱不存在时也跑一次同样开销的哈希校验，防用户枚举
_DUMMY_PASSWORD_HASH = hash_password("sora-login-timing-equalizer")


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=9, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class AuthUserResponse(BaseModel):
    id: str
    email: str
    email_verified: bool
    is_active: bool


class AuthResponse(BaseModel):
    ok: bool
    user: AuthUserResponse
    access_token: str | None = None


def user_response(user: User) -> AuthUserResponse:
    return AuthUserResponse(
        id=str(user.id),
        email=user.email,
        email_verified=user.email_verified_at is not None,
        is_active=bool(user.is_active),
    )


def client_ip(request: Request) -> str | None:
    # nginx 给主后端设的是 X-Real-IP=$remote_addr（真实客户端 IP，且不设 X-Forwarded-For），
    # 优先取它；XFF 是客户端可伪造的，只作兜底且取最后一个值（最接近服务器的一跳）。
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()[:100]
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[-1].strip()[:100]
    if request.client:
        return request.client.host[:100]
    return None


async def recent_failed_login_count(db: AsyncSession, email: str, ip: str | None) -> int:
    since = datetime.now(timezone.utc) - timedelta(minutes=settings.auth_login_window_minutes)
    stmt = select(func.count(LoginAttempt.id)).where(
        LoginAttempt.email == email,
        LoginAttempt.success == False,
        LoginAttempt.attempted_at >= since,
    )
    if ip:
        stmt = stmt.where(LoginAttempt.ip == ip)
    result = await db.execute(stmt)
    return int(result.scalar() or 0)


async def record_login_attempt(db: AsyncSession, email: str, ip: str | None, success: bool) -> None:
    db.add(LoginAttempt(email=email, ip=ip, success=success))
    await db.commit()


async def create_session(db: AsyncSession, request: Request, user: User) -> tuple[AuthSession, str]:
    token = new_session_token()
    session = AuthSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=session_expires_at(),
        user_agent=(request.headers.get("user-agent") or "")[:1000],
        ip=client_ip(request),
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session, token


@router.post("/register", response_model=AuthResponse)
async def register(body: RegisterRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    if not settings.auth_allow_registration:
        raise HTTPException(status_code=403, detail="Registration is disabled")

    email = normalize_email(body.email)
    existing = await db.execute(select(User).where(User.email == email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email already registered")

    user = User(
        email=email,
        password_hash=hash_password(body.password),
        email_verified_at=datetime.now(timezone.utc) if settings.auth_auto_verify_registration else None,
        is_active=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    _, token = await create_session(db, request, user)
    set_session_cookie(response, token)

    return AuthResponse(ok=True, user=user_response(user), access_token=token)


@router.post("/login", response_model=AuthResponse)
async def login(body: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    email = normalize_email(body.email)
    ip = client_ip(request)

    if await recent_failed_login_count(db, email, ip) >= settings.auth_login_max_failures:
        raise HTTPException(status_code=429, detail="Too many failed login attempts. Try again later.")

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    if not user:
        # 邮箱不存在也跑一次同样开销的哈希校验，抹平时序差异、防用户枚举
        verify_password(body.password, _DUMMY_PASSWORD_HASH)
        await record_login_attempt(db, email, ip, False)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not verify_password(body.password, user.password_hash):
        await record_login_attempt(db, email, ip, False)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not user.is_active:
        await record_login_attempt(db, email, ip, False)
        raise HTTPException(status_code=403, detail="Account is disabled")

    await record_login_attempt(db, email, ip, True)
    _, token = await create_session(db, request, user)
    set_session_cookie(response, token)

    return AuthResponse(ok=True, user=user_response(user), access_token=token)


@router.post("/logout")
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    token = get_request_token(request)
    if token:
        result = await db.execute(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
        session = result.scalar_one_or_none()
        if session:
            await db.delete(session)
            await db.commit()

    clear_session_cookie(response)
    return {"ok": True}


@router.get("/me", response_model=AuthUserResponse)
async def me(user: User = Depends(get_current_user)):
    return user_response(user)
