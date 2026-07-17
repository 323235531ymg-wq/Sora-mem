from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import traceback

from app.database import AsyncSessionLocal
from app.models.auth import AuthSession, LoginAttempt
from app.routers.diary import (
    generate_daily_diary,
    consolidate_weekly_diary,
    consolidate_monthly_diary,
    consolidate_yearly_diary,
)
from app.proactive import maybe_send_proactive_message
from app.routers.daily_signals import run_daily_weather_refresh
from app.models.app_setting import AppSetting
from app.models.draft_attachment import DraftAttachment
from app.utils.memory_maintenance import backfill_memory_embeddings, backfill_moment_embeddings, backfill_conversation_embeddings, backfill_diary_embeddings, backfill_project_file_chunk_embeddings, backfill_memory_source_embeddings, run_daily_memory_decay
from app.services.memory_archive import sync_memory_archive_state, evict_excess_consolidated_memories
from app.services.memory_consolidation import (
    run_due_memory_consolidation_retries,
    run_memory_post_save_tasks,
)
from app.services.memory_gateway import recover_stale_pending_memory_sources
from app.services.moment_images import cleanup_orphan_moment_images
from app.services.attachment_images import cleanup_orphan_attachment_images
from app.services.artifact_cleanup import cleanup_orphan_artifacts
from app.services.pending_choice_recovery import recover_stale_resuming_choices

scheduler = AsyncIOScheduler(timezone="Asia/Shanghai")
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
MEMORY_DECAY_LAST_RUN_KEY = "memory_decay_last_run_date"
MEMORY_DECAY_SCHEDULE_TIME = time(hour=4, minute=30)




async def get_bool_setting(db: AsyncSession, key: str, default: bool = True) -> bool:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()

    if not setting:
        return default

    return str(setting.value).lower() not in {"0", "false", "no", "off"}


async def _set_setting(db: AsyncSession, key: str, value: str) -> None:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    if setting:
        setting.value = value
        setting.updated_at = datetime.now(timezone.utc)
    else:
        db.add(AppSetting(key=key, value=value))


def _expected_memory_decay_run_date(now: datetime | None = None) -> date:
    local_now = (now or datetime.now(timezone.utc)).astimezone(SHANGHAI_TZ)
    if local_now.time().replace(tzinfo=None) < MEMORY_DECAY_SCHEDULE_TIME:
        return local_now.date() - timedelta(days=1)
    return local_now.date()


async def run_if_enabled(task_name: str, setting_key: str, task_func, **kwargs):
    async with AsyncSessionLocal() as db:
        try:
            enabled = await get_bool_setting(db, setting_key, True)
            if not enabled:
                print(f"[scheduler] {task_name} skipped: {setting_key}=false")
                return

            await task_func(db=db, **kwargs)
            await db.commit()
            print(f"[scheduler] {task_name} completed")
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] {task_name} skipped or failed: {repr(e)}")
            traceback.print_exc()


async def run_with_db(task_name: str, task_func, **kwargs):
    async with AsyncSessionLocal() as db:
        try:
            result = await task_func(db=db, **kwargs)
            await db.commit()
            if isinstance(result, dict):
                print(f"[scheduler] {task_name} completed: {result}")
            else:
                print(f"[scheduler] {task_name} completed")
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] {task_name} skipped or failed: {repr(e)}")
            traceback.print_exc()


async def daily_job():
    await run_if_enabled("daily diary", "diary_daily_auto_enabled", generate_daily_diary, days_offset=1)


async def weekly_job():
    await run_if_enabled("weekly diary", "diary_weekly_auto_consolidate", consolidate_weekly_diary, weeks_offset=1)


async def monthly_job():
    await run_if_enabled("monthly diary", "diary_monthly_auto_consolidate", consolidate_monthly_diary, months_offset=1)


async def yearly_job():
    await run_if_enabled("yearly diary", "diary_yearly_auto_consolidate", consolidate_yearly_diary, years_offset=1)


async def proactive_job():
    await run_with_db("proactive message", maybe_send_proactive_message)

async def daily_weather_job():
    async with AsyncSessionLocal() as db:
        try:
            await run_daily_weather_refresh(db)
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] daily weather refresh skipped or failed: {repr(e)}")
            traceback.print_exc()


async def _memory_decay_task(
    db: AsyncSession,
    *,
    run_date: date | None = None,
    steps: int = 1,
):
    result = None
    for _ in range(max(1, steps)):
        result = await run_daily_memory_decay(db)
    await sync_memory_archive_state(db)
    eviction = await evict_excess_consolidated_memories(db)
    await _set_setting(
        db,
        MEMORY_DECAY_LAST_RUN_KEY,
        (run_date or datetime.now(SHANGHAI_TZ).date()).isoformat(),
    )
    if eviction.get('deleted'):
        print(f'[scheduler] memory eviction: {eviction}')
    return result


async def memory_decay_job():
    await run_if_enabled("memory decay", "memory_decay_enabled", _memory_decay_task)


async def catch_up_memory_decay_if_needed() -> None:
    """Run one missed daily decay after startup.

    The stored date represents the Shanghai calendar day whose 04:30 run
    completed. Before 04:30, yesterday is the latest expected run date.
    """
    async with AsyncSessionLocal() as db:
        try:
            if not await get_bool_setting(db, "memory_decay_enabled", True):
                return

            expected_date = _expected_memory_decay_run_date()
            result = await db.execute(
                select(AppSetting).where(AppSetting.key == MEMORY_DECAY_LAST_RUN_KEY)
            )
            setting = result.scalar_one_or_none()

            if not setting:
                # Establish a baseline on first deployment. Historical runs
                # predate this marker and must not be applied a second time.
                await _set_setting(db, MEMORY_DECAY_LAST_RUN_KEY, expected_date.isoformat())
                await db.commit()
                print(f"[scheduler] memory decay baseline initialized: {expected_date.isoformat()}")
                return

            try:
                last_run_date = date.fromisoformat((setting.value or "").strip())
            except ValueError:
                await _set_setting(db, MEMORY_DECAY_LAST_RUN_KEY, expected_date.isoformat())
                await db.commit()
                print(
                    f"[scheduler] invalid memory decay marker reset: {setting.value!r}",
                    flush=True,
                )
                return

            if last_run_date >= expected_date:
                return

            missed_days = min(max((expected_date - last_run_date).days, 1), 30)
            result = await _memory_decay_task(
                db,
                run_date=expected_date,
                steps=missed_days,
            )
            await db.commit()
            print(
                f"[scheduler] memory decay catch-up completed: "
                f"last={last_run_date.isoformat()} expected={expected_date.isoformat()} "
                f"steps={missed_days} result={result}",
                flush=True,
            )
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] memory decay catch-up failed: {repr(e)}", flush=True)
            traceback.print_exc()


async def embedding_backfill_job():
    await run_if_enabled("embedding backfill", "memory_embedding_backfill_enabled", backfill_memory_embeddings)
    await run_if_enabled("moment embedding backfill", "memory_embedding_backfill_enabled", backfill_moment_embeddings)
    await run_if_enabled("conversation embedding backfill", "memory_embedding_backfill_enabled", backfill_conversation_embeddings)
    await run_if_enabled("diary embedding backfill", "memory_embedding_backfill_enabled", backfill_diary_embeddings)
    await run_if_enabled("chunk embedding backfill", "memory_embedding_backfill_enabled", backfill_project_file_chunk_embeddings)
    await run_if_enabled("source embedding backfill", "memory_embedding_backfill_enabled", backfill_memory_source_embeddings)


async def memory_source_recovery_job():
    async with AsyncSessionLocal() as db:
        try:
            result = await recover_stale_pending_memory_sources(
                db,
                stale_after_minutes=10,
                limit=100,
            )
            await db.commit()
        except Exception as exc:
            await db.rollback()
            print(f"[scheduler] memory source recovery failed: {repr(exc)}")
            traceback.print_exc()
            return

    for project_id in result.get("project_ids") or []:
        await run_memory_post_save_tasks(project_id)
    if result.get("scanned_groups"):
        print(f"[scheduler] memory source recovery completed: {result}")


async def memory_consolidation_retry_job():
    try:
        result = await run_due_memory_consolidation_retries(limit=3)
        if result.get("due"):
            print(f"[scheduler] memory consolidation retry completed: {result}")
    except Exception as exc:
        print(f"[scheduler] memory consolidation retry failed: {repr(exc)}")
        traceback.print_exc()


async def recover_memory_sources_on_startup() -> None:
    await memory_source_recovery_job()


async def cleanup_auth_records_job():
    """过期会话和老登录记录不清理会无限增长。"""
    now = datetime.now(timezone.utc)
    attempt_cutoff = now - timedelta(days=30)

    async with AsyncSessionLocal() as db:
        try:
            expired_sessions = await db.execute(
                delete(AuthSession).where(AuthSession.expires_at < now).returning(AuthSession.id)
            )
            old_attempts = await db.execute(
                delete(LoginAttempt).where(LoginAttempt.attempted_at < attempt_cutoff).returning(LoginAttempt.id)
            )
            n_sessions = len(expired_sessions.scalars().all())
            n_attempts = len(old_attempts.scalars().all())
            await db.commit()
            print(f"[scheduler] auth records cleanup completed: sessions={n_sessions} login_attempts={n_attempts}")
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] auth records cleanup skipped or failed: {repr(e)}")
            traceback.print_exc()


async def cleanup_draft_attachments_job():
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    async with AsyncSessionLocal() as db:
        try:
            result = await db.execute(
                delete(DraftAttachment)
                .where(DraftAttachment.created_at < cutoff)
                .returning(DraftAttachment.id)
            )
            deleted_ids = result.scalars().all()
            await db.commit()
            print(f"[scheduler] draft attachments cleanup completed: deleted={len(deleted_ids)}")
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] draft attachments cleanup skipped or failed: {repr(e)}")
            traceback.print_exc()


async def cleanup_orphan_moment_images_job():
    async with AsyncSessionLocal() as db:
        try:
            stats = await cleanup_orphan_moment_images(db, dry_run=False)
            print(f"[scheduler] Moment image cleanup completed: {stats}")
        except Exception as e:
            print(f"[scheduler] Moment image cleanup skipped or failed: {repr(e)}")
            traceback.print_exc()


async def cleanup_orphan_attachment_images_job():
    async with AsyncSessionLocal() as db:
        try:
            stats = await cleanup_orphan_attachment_images(db, dry_run=False)
            print(f"[scheduler] Attachment image cleanup completed: {stats}")
        except Exception as e:
            print(f"[scheduler] Attachment image cleanup skipped or failed: {repr(e)}")
            traceback.print_exc()


async def pending_choice_recovery_job():
    async with AsyncSessionLocal() as db:
        try:
            stats = await recover_stale_resuming_choices(db)
            await db.commit()
            if stats.get("recovered"):
                print(f"[scheduler] pending choice recovery completed: {stats}")
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] pending choice recovery skipped or failed: {repr(e)}")
            traceback.print_exc()


async def cleanup_orphan_artifacts_job():
    async with AsyncSessionLocal() as db:
        try:
            stats = await cleanup_orphan_artifacts(db, dry_run=False)
            await db.commit()
            print(f"[scheduler] Orphan artifact cleanup completed: {stats}")
        except Exception as e:
            await db.rollback()
            print(f"[scheduler] Orphan artifact cleanup skipped or failed: {repr(e)}")
            traceback.print_exc()



def start_scheduler():
    if scheduler.running:
        return

    scheduler.add_job(
        daily_job,
        CronTrigger(hour=3, minute=5, timezone="Asia/Shanghai"),
        id="daily_diary",
        replace_existing=True,
    )

    scheduler.add_job(
        weekly_job,
        CronTrigger(day_of_week="mon", hour=3, minute=15, timezone="Asia/Shanghai"),
        id="weekly_diary",
        replace_existing=True,
    )

    scheduler.add_job(
        monthly_job,
        CronTrigger(day=1, hour=3, minute=25, timezone="Asia/Shanghai"),
        id="monthly_diary",
        replace_existing=True,
    )

    scheduler.add_job(
        yearly_job,
        CronTrigger(month=1, day=1, hour=3, minute=35, timezone="Asia/Shanghai"),
        id="yearly_diary",
        replace_existing=True,
    )

    scheduler.add_job(
        daily_weather_job,
        CronTrigger(hour=0, minute=5, timezone="Asia/Shanghai"),
        id="daily_weather_refresh",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.add_job(
        proactive_job,
        "interval",
        minutes=10,
        id="proactive_message",
        replace_existing=True,
    )

    scheduler.add_job(
        cleanup_draft_attachments_job,
        CronTrigger(hour=4, minute=0, timezone="Asia/Shanghai"),
        id="draft_attachments_cleanup",
        replace_existing=True,
    )

    scheduler.add_job(
        cleanup_auth_records_job,
        CronTrigger(hour=4, minute=10, timezone="Asia/Shanghai"),
        id="auth_records_cleanup",
        replace_existing=True,
    )

    scheduler.add_job(
        cleanup_orphan_moment_images_job,
        CronTrigger(hour=4, minute=20, timezone="Asia/Shanghai"),
        id="moment_image_cleanup",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.add_job(
        cleanup_orphan_attachment_images_job,
        CronTrigger(hour=4, minute=25, timezone="Asia/Shanghai"),
        id="attachment_image_cleanup",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.add_job(
        memory_decay_job,
        CronTrigger(hour=4, minute=30, timezone="Asia/Shanghai"),
        id="memory_decay",
        replace_existing=True,
    )

    scheduler.add_job(
        cleanup_orphan_artifacts_job,
        CronTrigger(hour=4, minute=35, timezone="Asia/Shanghai"),
        id="artifact_cleanup",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.add_job(
        embedding_backfill_job,
        "interval",
        hours=1,
        id="memory_embedding_backfill",
        replace_existing=True,
    )

    scheduler.add_job(
        memory_source_recovery_job,
        "interval",
        minutes=5,
        id="memory_source_recovery",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.add_job(
        memory_consolidation_retry_job,
        "interval",
        minutes=10,
        id="memory_consolidation_retry",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.add_job(
        pending_choice_recovery_job,
        "interval",
        minutes=5,
        id="pending_choice_recovery",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    scheduler.start()
    print("[scheduler] started")


def shutdown_scheduler():
    if scheduler.running:
        scheduler.shutdown()
        print("[scheduler] stopped")
