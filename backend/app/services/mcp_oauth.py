from __future__ import annotations

import html
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from pydantic import AnyHttpUrl
from sqlalchemy import select
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from app.auth.security import hash_token, normalize_email, verify_password
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.auth import AuthSession, User


MCP_SCOPE = "sora"
ACCESS_TOKEN_TTL_SECONDS = 60 * 60
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60
AUTH_CODE_TTL_SECONDS = 5 * 60


class PersistentSingleUserOAuthProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]
):
    def __init__(self, public_base_url: str, state_file: Path):
        self.public_base_url = public_base_url.rstrip("/")
        self.login_url = f"{self.public_base_url}/login"
        self.state_file = state_file
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.auth_codes: dict[str, AuthorizationCode] = {}
        self.access_tokens: dict[str, AccessToken] = {}
        self.refresh_tokens: dict[str, RefreshToken] = {}
        self.pending_authorizations: dict[str, dict[str, Any]] = {}
        self._load_state()

    def _load_state(self) -> None:
        if not self.state_file.exists():
            return
        try:
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.clients = {
                key: OAuthClientInformationFull.model_validate(value)
                for key, value in (payload.get("clients") or {}).items()
            }
            self.access_tokens = {
                key: AccessToken.model_validate(value)
                for key, value in (payload.get("access_tokens") or {}).items()
            }
            self.refresh_tokens = {
                key: RefreshToken.model_validate(value)
                for key, value in (payload.get("refresh_tokens") or {}).items()
            }
            self._remove_expired_tokens()
        except Exception as exc:
            raise RuntimeError(f"Failed to load MCP OAuth state: {exc}") from exc

    def _persist_state(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "clients": {
                key: value.model_dump(mode="json")
                for key, value in self.clients.items()
            },
            "access_tokens": {
                key: value.model_dump(mode="json")
                for key, value in self.access_tokens.items()
            },
            "refresh_tokens": {
                key: value.model_dump(mode="json")
                for key, value in self.refresh_tokens.items()
            },
        }
        temp_path = self.state_file.with_suffix(self.state_file.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.chmod(temp_path, 0o600)
        temp_path.replace(self.state_file)
        os.chmod(self.state_file, 0o600)

    def _remove_expired_tokens(self) -> None:
        now = int(time.time())
        self.access_tokens = {
            key: value
            for key, value in self.access_tokens.items()
            if value.expires_at is None or value.expires_at > now
        }
        self.refresh_tokens = {
            key: value
            for key, value in self.refresh_tokens.items()
            if value.expires_at is None or value.expires_at > now
        }

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.client_id:
            raise ValueError("Missing OAuth client_id")
        self.clients[client_info.client_id] = client_info
        self._persist_state()

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if not client.client_id:
            raise ValueError("Missing OAuth client_id")
        login_state = secrets.token_urlsafe(32)
        self.pending_authorizations[login_state] = {
            "oauth_state": params.state,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "code_challenge": params.code_challenge,
            "client_id": client.client_id,
            "scopes": params.scopes or [MCP_SCOPE],
            "resource": params.resource,
            "created_at": time.time(),
        }
        return f"{self.login_url}?state={login_state}"

    async def _verify_session_cookie(self, request: Request) -> User | None:
        token = request.cookies.get(settings.auth_cookie_name)
        if not token:
            return None
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(AuthSession, User)
                .join(User, AuthSession.user_id == User.id)
                .where(AuthSession.token_hash == hash_token(token))
            )
            row = result.first()
            if not row:
                return None
            session, user = row
            if session.expires_at.timestamp() <= time.time() or not user.is_active:
                return None
            return user

    async def _verify_credentials(self, email: str, password: str) -> User | None:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(User).where(User.email == normalize_email(email))
            )
            user = result.scalar_one_or_none()
            if not user or not user.is_active:
                return None
            if not verify_password(password, user.password_hash):
                return None
            return user

    def _pending(self, state: str) -> dict[str, Any]:
        pending = self.pending_authorizations.get(state)
        if not pending:
            raise HTTPException(400, "Invalid or expired authorization request")
        if time.time() - float(pending.get("created_at") or 0) > AUTH_CODE_TTL_SECONDS:
            self.pending_authorizations.pop(state, None)
            raise HTTPException(400, "Authorization request expired")
        return pending

    def _complete_authorization(self, state: str) -> str:
        pending = self._pending(state)
        code = f"sora_code_{secrets.token_urlsafe(32)}"
        auth_code = AuthorizationCode(
            code=code,
            client_id=pending["client_id"],
            redirect_uri=pending["redirect_uri"],
            redirect_uri_provided_explicitly=bool(
                pending["redirect_uri_provided_explicitly"]
            ),
            expires_at=time.time() + AUTH_CODE_TTL_SECONDS,
            scopes=pending["scopes"],
            code_challenge=pending["code_challenge"],
            resource=pending.get("resource"),
        )
        self.auth_codes[code] = auth_code
        self.pending_authorizations.pop(state, None)
        return construct_redirect_uri(
            pending["redirect_uri"],
            code=code,
            state=pending.get("oauth_state"),
        )

    async def login_page(self, request: Request) -> Response:
        state = request.query_params.get("state") or ""
        self._pending(state)

        safe_state = html.escape(state, quote=True)
        action = html.escape(f"{self.public_base_url}/login/callback", quote=True)
        return HTMLResponse(
            f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Sora MCP 授权</title>
  <style>
    body {{ font-family: system-ui,sans-serif; max-width: 420px; margin: 10vh auto; padding: 24px; color: #222; }}
    form {{ display: grid; gap: 14px; }}
    input,button {{ font: inherit; padding: 11px 12px; border-radius: 9px; border: 1px solid #bbb; }}
    button {{ cursor: pointer; background: #222; color: white; }}
    p {{ color: #666; line-height: 1.5; }}
  </style>
</head>
<body>
  <h2>连接 Sora MCP</h2>
  <p>使用现有的 Sora 单账号登录，授权 Claude 或 ChatGPT 访问记忆工具。</p>
  <form action="{action}" method="post">
    <input type="hidden" name="state" value="{safe_state}">
    <label>邮箱<br><input name="email" type="email" autocomplete="email" required></label>
    <label>密码<br><input name="password" type="password" autocomplete="current-password" required></label>
    <button type="submit">授权连接</button>
  </form>
</body>
</html>"""
        )

    async def login_callback(self, request: Request) -> Response:
        form = await request.form()
        state = form.get("state")
        email = form.get("email")
        password = form.get("password")
        if not all(isinstance(value, str) for value in (state, email, password)):
            raise HTTPException(400, "Missing login fields")
        self._pending(state)
        if not await self._verify_credentials(email, password):
            raise HTTPException(401, "邮箱或密码不正确")
        return RedirectResponse(self._complete_authorization(state), status_code=302)

    async def load_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: str,
    ) -> AuthorizationCode | None:
        code = self.auth_codes.get(authorization_code)
        if not code or code.client_id != client.client_id or code.expires_at <= time.time():
            return None
        return code

    def _issue_tokens(
        self,
        client_id: str,
        scopes: list[str],
        resource: str | None,
    ) -> OAuthToken:
        now = int(time.time())
        access_value = f"sora_at_{secrets.token_urlsafe(40)}"
        refresh_value = f"sora_rt_{secrets.token_urlsafe(40)}"
        self.access_tokens[access_value] = AccessToken(
            token=access_value,
            client_id=client_id,
            scopes=scopes,
            expires_at=now + ACCESS_TOKEN_TTL_SECONDS,
            resource=resource,
        )
        self.refresh_tokens[refresh_value] = RefreshToken(
            token=refresh_value,
            client_id=client_id,
            scopes=scopes,
            expires_at=now + REFRESH_TOKEN_TTL_SECONDS,
        )
        self._persist_state()
        return OAuthToken(
            access_token=access_value,
            refresh_token=refresh_value,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(scopes),
        )

    async def exchange_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: AuthorizationCode,
    ) -> OAuthToken:
        if authorization_code.code not in self.auth_codes or not client.client_id:
            raise TokenError("invalid_grant", "Invalid authorization code")
        self.auth_codes.pop(authorization_code.code, None)
        return self._issue_tokens(
            client.client_id,
            authorization_code.scopes,
            authorization_code.resource,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        access_token = self.access_tokens.get(token)
        if not access_token:
            return None
        if access_token.expires_at is not None and access_token.expires_at <= time.time():
            self.access_tokens.pop(token, None)
            self._persist_state()
            return None
        return access_token

    async def load_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: str,
    ) -> RefreshToken | None:
        token = self.refresh_tokens.get(refresh_token)
        if not token or token.client_id != client.client_id:
            return None
        if token.expires_at is not None and token.expires_at <= time.time():
            self.refresh_tokens.pop(refresh_token, None)
            self._persist_state()
            return None
        return token

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        if not client.client_id or refresh_token.token not in self.refresh_tokens:
            raise TokenError("invalid_grant", "Invalid refresh token")
        requested_scopes = scopes or refresh_token.scopes
        if not set(requested_scopes).issubset(set(refresh_token.scopes)):
            raise TokenError("invalid_scope", "Requested scope was not originally granted")
        self.refresh_tokens.pop(refresh_token.token, None)
        return self._issue_tokens(client.client_id, requested_scopes, None)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.access_tokens.pop(token.token, None)
        self.refresh_tokens.pop(token.token, None)
        self._persist_state()


def build_mcp_oauth() -> tuple[
    PersistentSingleUserOAuthProvider,
    AuthSettings,
] | None:
    if os.getenv("MCP_OAUTH_ENABLED", "").strip().lower() not in {"1", "true", "yes"}:
        return None

    public_base_url = os.getenv(
        "MCP_PUBLIC_BASE_URL",
        "http://localhost:8000/mcp-auth",
    ).rstrip("/")
    resource_url = os.getenv(
        "MCP_RESOURCE_URL",
        f"{public_base_url}/mcp",
    )
    state_file = Path(
        os.getenv(
            "MCP_OAUTH_STATE_FILE",
            "/root/sora/backend/data/mcp_oauth_state.json",
        )
    )
    provider = PersistentSingleUserOAuthProvider(public_base_url, state_file)
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(public_base_url),
        resource_server_url=AnyHttpUrl(resource_url),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=[MCP_SCOPE],
            default_scopes=[MCP_SCOPE],
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=[MCP_SCOPE],
    )
    return provider, auth
