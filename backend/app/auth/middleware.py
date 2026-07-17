from __future__ import annotations

from datetime import datetime, timedelta, timezone

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from sqlalchemy import select

from app.auth.security import hash_token
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.auth import AuthSession, User


PUBLIC_PATH_PREFIXES = (
    "/auth/",
    "/health",
    "/uploads/backgrounds/",
    # 安卓原生插件回传屏幕时间/健康数据用；靠 X-Sora-Signal-Key 鉴权
    # (daily_signals.require_signal_key，key 未配置时拒绝)，读数据的 GET 端点仍走登录。
    "/daily-signals/import",
    "/daily-signals/background-import",
)

# last_used_at 只是会话活跃度参考，不需要每个请求都写库
LAST_USED_UPDATE_INTERVAL = timedelta(minutes=5)

PUBLIC_EXACT_PATHS = {
    "",
    "/",
    "/health",
}


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path

        if request.method == "OPTIONS":
            return await call_next(request)

        if path in PUBLIC_EXACT_PATHS or any(path.startswith(prefix) for prefix in PUBLIC_PATH_PREFIXES):
            return await call_next(request)

        token = request.cookies.get(settings.auth_cookie_name)
        if not token:
            auth_header = request.headers.get("authorization") or ""
            scheme, _, header_token = auth_header.partition(" ")
            if scheme.lower() == "bearer" and header_token.strip():
                token = header_token.strip()

        if not token:
            return JSONResponse({"detail": "Not authenticated"}, status_code=401)

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(AuthSession, User)
                .join(User, AuthSession.user_id == User.id)
                .where(AuthSession.token_hash == hash_token(token))
            )
            row = result.first()
            if not row:
                return JSONResponse({"detail": "Invalid session"}, status_code=401)

            session, user = row
            now = datetime.now(timezone.utc)
            if session.expires_at <= now or not user.is_active:
                return JSONResponse({"detail": "Session expired"}, status_code=401)

            if session.last_used_at is None or now - session.last_used_at >= LAST_USED_UPDATE_INTERVAL:
                session.last_used_at = now
                await db.commit()

        return await call_next(request)
