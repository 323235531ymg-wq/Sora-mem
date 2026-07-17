from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from datetime import datetime, timezone
from sqlalchemy import select
import asyncio
import json
import secrets
import time

from app.auth.security import hash_token
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.auth import AuthSession, User

router = APIRouter(tags=["websocket"])

WS_TICKET_TTL_SECONDS = 30
_ws_tickets: dict[str, float] = {}
_ws_ticket_lock = asyncio.Lock()


async def _issue_ws_ticket() -> str:
    now = time.monotonic()
    ticket = secrets.token_urlsafe(32)
    async with _ws_ticket_lock:
        expired = [key for key, expires_at in _ws_tickets.items() if expires_at <= now]
        for key in expired:
            _ws_tickets.pop(key, None)
        _ws_tickets[ticket] = now + WS_TICKET_TTL_SECONDS
    return ticket


async def _consume_ws_ticket(ticket: str | None) -> bool:
    if not ticket:
        return False
    now = time.monotonic()
    async with _ws_ticket_lock:
        expires_at = _ws_tickets.pop(ticket, None)
    return expires_at is not None and expires_at > now


async def _verify_ws_token(token: str | None) -> bool:
    if not token:
        return False
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(AuthSession, User)
            .join(User, AuthSession.user_id == User.id)
            .where(AuthSession.token_hash == hash_token(token))
        )
        row = result.first()
        if not row:
            return False
        session, user = row
        now = datetime.now(timezone.utc)
        return session.expires_at > now and user.is_active


class EventConnectionManager:
    def __init__(self):
        self.active_connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        async with self._lock:
            self.active_connections.add(websocket)
            count = len(self.active_connections)
        print(f"[ws] connected, active={count}")

    async def disconnect(self, websocket: WebSocket):
        async with self._lock:
            self.active_connections.discard(websocket)
            count = len(self.active_connections)
        print(f"[ws] disconnected, active={count}")

    async def broadcast(self, event: dict):
        message = json.dumps(event, ensure_ascii=False, default=str)

        async with self._lock:
            connections = list(self.active_connections)

        print(f"[ws] broadcast type={event.get('type')} connections={len(connections)}")

        stale = []
        for websocket in connections:
            try:
                await websocket.send_text(message)
            except Exception:
                stale.append(websocket)

        if stale:
            async with self._lock:
                for websocket in stale:
                    self.active_connections.discard(websocket)


event_manager = EventConnectionManager()


@router.post("/ws/ticket")
async def websocket_ticket():
    """Issue a short-lived, single-use ticket after normal HTTP authentication."""
    ticket = await _issue_ws_ticket()
    return {"ticket": ticket, "expires_in": WS_TICKET_TTL_SECONDS}


@router.websocket("/ws/events")
async def websocket_events(websocket: WebSocket):
    ticket = websocket.query_params.get("ticket")
    if ticket:
        authenticated = await _consume_ws_ticket(ticket)
    else:
        token = websocket.cookies.get(settings.auth_cookie_name)
        authenticated = await _verify_ws_token(token)
    if not authenticated:
        await websocket.close(code=4401, reason="Not authenticated")
        return
    await event_manager.connect(websocket)
    try:
        await websocket.send_json({"type": "connected", "channel": "events"})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await event_manager.disconnect(websocket)
    except Exception:
        await event_manager.disconnect(websocket)


async def broadcast_event(event: dict):
    await event_manager.broadcast(event)
