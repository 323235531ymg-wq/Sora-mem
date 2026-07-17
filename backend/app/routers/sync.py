from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.app_setting import AppSetting
from app.models.conversation import Conversation, Message
from app.models.diary import Diary
from app.models.memory import Memory
from app.models.book import Book
from app.models.moment import Moment, MomentComment


router = APIRouter(prefix="/sync", tags=["sync"])


def _format_version(count: int | None, latest: datetime | None) -> str:
    return f"{count or 0}:{latest.isoformat() if latest else ''}"


async def _table_version(db: AsyncSession, model, column) -> str:
    result = await db.execute(select(func.count(), func.max(column)).select_from(model))
    count, latest = result.one()
    return _format_version(count, latest)


@router.get("/versions")
async def get_sync_versions(db: AsyncSession = Depends(get_db)):
    return {
        "conversations": await _table_version(db, Conversation, Conversation.updated_at),
        "messages": await _table_version(db, Message, Message.created_at),
        "moments": await _table_version(db, Moment, Moment.updated_at),
        "moment_comments": await _table_version(db, MomentComment, MomentComment.created_at),
        "memories": await _table_version(db, Memory, Memory.updated_at),
        "diary": await _table_version(db, Diary, Diary.updated_at),
        "settings": await _table_version(db, AppSetting, AppSetting.updated_at),
        "books": await _table_version(db, Book, Book.updated_at),
    }
