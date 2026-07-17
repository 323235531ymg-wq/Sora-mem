from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from app.database import get_db
from app.models.push_subscription import PushSubscription
from app.models.app_setting import AppSetting
import json

router = APIRouter(prefix="/push", tags=["push"])


class SubscribeRequest(BaseModel):
    endpoint: str
    p256dh: str
    auth: str
    user_agent: str | None = None


@router.post("/subscribe")
async def subscribe(body: SubscribeRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(PushSubscription).where(PushSubscription.endpoint == body.endpoint)
    )
    existing = result.scalar_one_or_none()
    if existing:
        existing.p256dh = body.p256dh
        existing.auth = body.auth
        existing.user_agent = body.user_agent
    else:
        db.add(PushSubscription(
            endpoint=body.endpoint,
            p256dh=body.p256dh,
            auth=body.auth,
            user_agent=body.user_agent,
        ))
    await db.commit()
    return {"ok": True}


@router.delete("/unsubscribe")
async def unsubscribe(body: SubscribeRequest, db: AsyncSession = Depends(get_db)):
    await db.execute(
        delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint)
    )
    await db.commit()
    return {"ok": True}


@router.get("/vapid-public-key")
async def get_vapid_public_key(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(AppSetting).where(AppSetting.key == "vapid_public_key")
    )
    setting = result.scalar_one_or_none()
    if not setting:
        raise HTTPException(status_code=404, detail="VAPID not configured")
    return {"public_key": setting.value}
