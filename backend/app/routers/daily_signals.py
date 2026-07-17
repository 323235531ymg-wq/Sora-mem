from __future__ import annotations

import asyncio
import json
import secrets
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.daily_signal import DailySignal
from app.utils.llm import get_app_settings, memory_completion


router = APIRouter(prefix="/daily-signals", tags=["daily_signals"])

BEIJING_ZONE = ZoneInfo("Asia/Shanghai")
WEATHER_CACHE_TTL = timedelta(hours=2)
WEATHER_LOCATION_CHANGE_KM = 10.0


def require_signal_key(x_sora_signal_key: str | None = Header(default=None)) -> None:
    expected = getattr(settings, "daily_signals_key", None)
    if not expected:
        raise HTTPException(status_code=401, detail="Daily signal key is not configured")
    if not secrets.compare_digest(str(x_sora_signal_key or ""), str(expected)):
        raise HTTPException(status_code=401, detail="Invalid daily signal key")


def require_device_signal_key(x_sora_device_key: str | None = Header(default=None)) -> None:
    expected = getattr(settings, "daily_signals_device_key", None)
    if not expected:
        raise HTTPException(status_code=401, detail="Device signal key is not configured")
    if not secrets.compare_digest(str(x_sora_device_key or ""), str(expected)):
        raise HTTPException(status_code=401, detail="Invalid device signal key")


class AppUsageItem(BaseModel):
    package: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    duration_seconds: int = Field(ge=0)
    system: bool = False


class SignalLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    label: Optional[str] = Field(default=None, max_length=160)
    accuracy_m: Optional[float] = Field(default=None, ge=0)


class DailySignalImport(BaseModel):
    date: date
    screen_time_minutes: Optional[int] = Field(default=None, ge=0)
    app_usage: Optional[list[AppUsageItem]] = None
    pickup_count: Optional[int] = Field(default=None, ge=0)
    sleep_minutes: Optional[int] = Field(default=None, ge=0)
    step_count: Optional[int] = Field(default=None, ge=0)
    active_minutes: Optional[int] = Field(default=None, ge=0)
    resting_heart_rate: Optional[float] = Field(default=None, ge=0)
    collected_at: Optional[datetime] = None
    device_timezone: Optional[str] = Field(default=None, max_length=64)
    raw_payload: Optional[dict[str, Any]] = None
    location: Optional[SignalLocation] = None
    refresh_weather: bool = True


def serialize_signal(signal: DailySignal) -> dict:
    return {
        "id": str(signal.id),
        "date": signal.signal_date.isoformat(),
        "screen_time_minutes": signal.screen_time_minutes,
        "app_usage": signal.app_usage or [],
        "pickup_count": signal.pickup_count,
        "sleep_minutes": signal.sleep_minutes,
        "step_count": signal.step_count,
        "active_minutes": signal.active_minutes,
        "resting_heart_rate": signal.resting_heart_rate,
        "weather": signal.weather or {},
        "clothing_guide": signal.clothing_guide,
        "weather_updated_at": signal.weather_updated_at.isoformat() if signal.weather_updated_at else None,
        "clothing_guide_generated_at": (
            signal.clothing_guide_generated_at.isoformat()
            if signal.clothing_guide_generated_at
            else None
        ),
        "collected_at": signal.collected_at.isoformat() if signal.collected_at else None,
        "device_timezone": signal.device_timezone,
        "raw_payload": signal.raw_payload or {},
        "created_at": signal.created_at.isoformat() if signal.created_at else None,
        "updated_at": signal.updated_at.isoformat() if signal.updated_at else None,
    }


async def _upsert_signal(
    db: AsyncSession,
    payload: DailySignalImport,
) -> DailySignal:
    result = await db.execute(
        select(DailySignal).where(DailySignal.signal_date == payload.date)
    )
    signal = result.scalar_one_or_none()

    provided = payload.model_dump(exclude_unset=True)
    provided.pop("date", None)
    provided.pop("location", None)
    provided.pop("refresh_weather", None)
    updatable_fields = {
        "screen_time_minutes",
        "app_usage",
        "pickup_count",
        "sleep_minutes",
        "step_count",
        "active_minutes",
        "resting_heart_rate",
        "collected_at",
        "device_timezone",
        "raw_payload",
    }
    values = {key: value for key, value in provided.items() if key in updatable_fields}
    if values.get("app_usage") is None and "app_usage" in values:
        values["app_usage"] = []

    if signal:
        for key, value in values.items():
            current = getattr(signal, key)
            should_merge = key == "raw_payload"
            if should_merge and isinstance(current, dict) and isinstance(value, dict):
                setattr(signal, key, {**current, **value})
            else:
                setattr(signal, key, value)
    else:
        signal = DailySignal(signal_date=payload.date, **values)
        db.add(signal)

    await db.flush()
    return signal


def _weather_text(code: int | None) -> str:
    if code == 0:
        return "晴"
    if code in {1, 2}:
        return "晴间多云"
    if code == 3:
        return "阴"
    if code in {45, 48}:
        return "有雾"
    if code in {51, 53, 55, 56, 57}:
        return "毛毛雨"
    if code in {61, 63, 65, 66, 67, 80, 81, 82}:
        return "有雨"
    if code in {71, 73, 75, 77, 85, 86}:
        return "有雪"
    if code in {95, 96, 99}:
        return "雷雨"
    return "天气变化"


def _first(values: Any) -> Any:
    return values[0] if isinstance(values, list) and values else None


async def _fetch_weather(location: SignalLocation, timezone_name: str) -> dict[str, Any]:
    try:
        ZoneInfo(timezone_name)
        requested_timezone = timezone_name
    except (ZoneInfoNotFoundError, ValueError):
        requested_timezone = "auto"

    params = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "timezone": requested_timezone,
        "forecast_days": 1,
        "current": (
            "temperature_2m,apparent_temperature,relative_humidity_2m,"
            "precipitation,weather_code,wind_speed_10m"
        ),
        "daily": (
            "weather_code,temperature_2m_max,temperature_2m_min,"
            "apparent_temperature_max,apparent_temperature_min,"
            "precipitation_probability_max,precipitation_sum,wind_speed_10m_max"
        ),
    }
    city_label = (location.label or "").strip() or None
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
        response.raise_for_status()
        if not city_label:
            try:
                reverse = await client.get(
                    "https://nominatim.openstreetmap.org/reverse",
                    params={
                        "lat": location.latitude,
                        "lon": location.longitude,
                        "format": "jsonv2",
                        "zoom": 10,
                        "addressdetails": 1,
                        "accept-language": "en",
                    },
                    headers={"User-Agent": "SoraConsole/1.0"},
                )
                reverse.raise_for_status()
                address = (reverse.json().get("address") or {})
                city_label = next((address.get(key) for key in ("city", "town", "municipality", "county", "state") if address.get(key)), None)
            except Exception as error:
                print(f"[daily_signals_weather] reverse_geocode_failed error={type(error).__name__}")
    data = response.json()
    current = data.get("current") or {}
    daily = data.get("daily") or {}
    code = current.get("weather_code")
    if code is None:
        code = _first(daily.get("weather_code"))

    return {
        "provider": "open-meteo",
        "attribution": "Weather data by Open-Meteo.com",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "timezone": data.get("timezone") or requested_timezone,
        "location": {
            "latitude": round(location.latitude, 2),
            "longitude": round(location.longitude, 2),
            "label": city_label,
        },
        "condition": _weather_text(int(code)) if code is not None else "天气变化",
        "weather_code": code,
        "current": {
            "temperature_c": current.get("temperature_2m"),
            "apparent_temperature_c": current.get("apparent_temperature"),
            "relative_humidity_percent": current.get("relative_humidity_2m"),
            "precipitation_mm": current.get("precipitation"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
            "observed_at": current.get("time"),
        },
        "daily": {
            "temperature_max_c": _first(daily.get("temperature_2m_max")),
            "temperature_min_c": _first(daily.get("temperature_2m_min")),
            "apparent_temperature_max_c": _first(daily.get("apparent_temperature_max")),
            "apparent_temperature_min_c": _first(daily.get("apparent_temperature_min")),
            "precipitation_probability_max_percent": _first(daily.get("precipitation_probability_max")),
            "precipitation_sum_mm": _first(daily.get("precipitation_sum")),
            "wind_speed_max_kmh": _first(daily.get("wind_speed_10m_max")),
        },
    }


def _distance_km(first: dict[str, Any] | None, second: SignalLocation) -> float | None:
    if not isinstance(first, dict):
        return None
    try:
        lat1 = float(first["latitude"])
        lon1 = float(first["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    lat2 = float(second.latitude)
    lon2 = float(second.longitude)
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 6371.0 * 2 * asin(sqrt(a))


async def _generate_clothing_guide(db: AsyncSession, weather: dict[str, Any]) -> str:
    names = await get_app_settings(db, ["profile_assistant_name", "profile_user_name", "profile_response_style"])
    assistant_name = (names.get("profile_assistant_name") or "Sora").strip() or "Sora"
    user_name = (names.get("profile_user_name") or "我").strip() or "我"
    response_style = (names.get("profile_response_style") or "").strip()
    style_line = f"- 用你一贯的语气/风格写这句话（{response_style}），但仍要自然简短、只一句。" if response_style else ""
    prompt = f"""你是{assistant_name}。请根据天气，为{user_name}写一句今天的穿衣指南。

天气数据：
{json.dumps(weather, ensure_ascii=False)}

要求：
- 只输出一句自然、温暖、具体的中文，20到45个汉字。
- 结合体感温度、最高最低温、降水和风；不要机械罗列数字。
- 可以提醒带伞或增减衣物，不要使用“用户”指代对方。
{style_line}
- 不要标题、引号、项目符号或解释。"""
    async with asyncio.timeout(45):
        raw = await memory_completion(
            db,
            [{"role": "user", "content": prompt}],
            max_tokens=100,
            temperature=0.6,
        )
    guide = " ".join((raw or "").strip().splitlines()).strip(" \"'“”")
    for prefix in ("穿衣指南：", "今日穿衣：", "建议："):
        if guide.startswith(prefix):
            guide = guide[len(prefix):].strip()
    return guide[:80]


async def _refresh_weather_and_guide(
    db: AsyncSession,
    signal: DailySignal,
    payload: DailySignalImport,
) -> None:
    location = payload.location
    if not payload.refresh_weather or location is None:
        return
    if payload.date != datetime.now(BEIJING_ZONE).date():
        return

    now = datetime.now(timezone.utc)
    previous_location = (signal.weather or {}).get("location")
    distance = _distance_km(previous_location, location)
    location_changed = distance is None or distance >= WEATHER_LOCATION_CHANGE_KM
    location_label_missing = not isinstance(previous_location, dict) or not previous_location.get("label")
    weather_stale = (
        signal.weather_updated_at is None
        or now - signal.weather_updated_at >= WEATHER_CACHE_TTL
    )
    weather = signal.weather or {}
    if weather_stale or location_changed or location_label_missing:
        try:
            weather = await _fetch_weather(location, payload.device_timezone or "Asia/Shanghai")
        except Exception as error:
            print(f"[daily_signals_weather] fetch_failed error={type(error).__name__}")
            return
        signal.weather = weather
        signal.weather_updated_at = now
    elif not weather:
        return
    if signal.clothing_guide and not location_changed:
        return

    try:
        guide = await _generate_clothing_guide(db, weather)
    except Exception as error:
        print(f"[daily_signals_weather] guide_failed error={type(error).__name__}")
        return
    if guide:
        signal.clothing_guide = guide
        signal.clothing_guide_generated_at = now


async def run_daily_weather_refresh(db: AsyncSession) -> bool:
    """定时任务：用最近已知位置为『今天』拉天气+生成穿衣指南，upsert 今天的行。与手机采集数据无关。"""
    today = datetime.now(BEIJING_ZONE).date()
    result = await db.execute(
        select(DailySignal).order_by(DailySignal.signal_date.desc()).limit(30)
    )
    last_location = None
    for candidate in result.scalars().all():
        weather = candidate.weather if isinstance(candidate.weather, dict) else {}
        location_value = weather.get("location") if isinstance(weather, dict) else None
        if (
            isinstance(location_value, dict)
            and location_value.get("latitude") is not None
            and location_value.get("longitude") is not None
        ):
            last_location = location_value
            break
    if not last_location:
        print("[daily_signals_weather] daily_refresh skipped: no known location")
        return False

    try:
        location = SignalLocation(
            latitude=float(last_location["latitude"]),
            longitude=float(last_location["longitude"]),
            label=last_location.get("label"),
        )
    except (TypeError, ValueError, KeyError) as error:
        print(f"[daily_signals_weather] daily_refresh bad_location error={type(error).__name__}")
        return False

    try:
        weather = await _fetch_weather(location, "Asia/Shanghai")
    except Exception as error:
        print(f"[daily_signals_weather] daily_refresh fetch_failed error={type(error).__name__}")
        return False

    now = datetime.now(timezone.utc)
    result = await db.execute(select(DailySignal).where(DailySignal.signal_date == today))
    signal = result.scalar_one_or_none()
    if signal is None:
        signal = DailySignal(signal_date=today)
        db.add(signal)
    signal.weather = weather
    signal.weather_updated_at = now
    try:
        guide = await _generate_clothing_guide(db, weather)
    except Exception as error:
        print(f"[daily_signals_weather] daily_refresh guide_failed error={type(error).__name__}")
        guide = None
    if guide:
        signal.clothing_guide = guide
        signal.clothing_guide_generated_at = now
    await db.commit()
    print(f"[daily_signals_weather] daily_refresh done date={today} label={location.label}")
    return True


@router.get("")
async def get_daily_signal(
    date_value: date = Query(..., alias="date"),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(DailySignal).where(DailySignal.signal_date == date_value)
    )
    signal = result.scalar_one_or_none()
    if not signal:
        return {"ok": True, "signal": None}
    return {"ok": True, "signal": serialize_signal(signal)}


@router.get("/range")
async def get_daily_signal_range(
    start: date = Query(...),
    end: date = Query(...),
    db: AsyncSession = Depends(get_db),
):
    if end < start:
        raise HTTPException(status_code=400, detail="end must be on or after start")
    if (end - start).days > 366:
        raise HTTPException(status_code=400, detail="date range cannot exceed 366 days")

    result = await db.execute(
        select(DailySignal)
        .where(DailySignal.signal_date >= start)
        .where(DailySignal.signal_date <= end)
        .order_by(DailySignal.signal_date.asc())
    )
    return {
        "ok": True,
        "signals": [serialize_signal(signal) for signal in result.scalars().all()],
    }


@router.get("/chat-heatmap")
async def get_chat_heatmap(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    db: AsyncSession = Depends(get_db),
):
    start_local = datetime(year, month, 1, tzinfo=BEIJING_ZONE)
    if month == 12:
        end_local = datetime(year + 1, 1, 1, tzinfo=BEIJING_ZONE)
    else:
        end_local = datetime(year, month + 1, 1, tzinfo=BEIJING_ZONE)

    result = await db.execute(
        text(
            """
            SELECT
                (created_at AT TIME ZONE 'Asia/Shanghai')::date AS chat_date,
                COUNT(*)::int AS message_count,
                COALESCE(SUM(char_length(content)), 0)::bigint AS character_count,
                COALESCE(SUM(CASE WHEN role = 'user' THEN char_length(content) ELSE 0 END), 0)::bigint AS user_character_count,
                COALESCE(SUM(CASE WHEN role = 'assistant' THEN char_length(content) ELSE 0 END), 0)::bigint AS assistant_character_count
            FROM messages
            WHERE created_at >= :start_utc AND created_at < :end_utc
            GROUP BY chat_date
            ORDER BY chat_date ASC
            """
        ),
        {
            "start_utc": start_local.astimezone(timezone.utc),
            "end_utc": end_local.astimezone(timezone.utc),
        },
    )
    rows = result.mappings().all()
    active_by_date = {row["chat_date"]: row for row in rows}
    days = []
    for day_number in range(1, monthrange(year, month)[1] + 1):
        day = date(year, month, day_number)
        row = active_by_date.get(day)
        days.append({
            "date": day.isoformat(),
            "message_count": int(row["message_count"]) if row else 0,
            "character_count": int(row["character_count"]) if row else 0,
            "user_character_count": int(row["user_character_count"]) if row else 0,
            "assistant_character_count": int(row["assistant_character_count"]) if row else 0,
        })

    return {
        "ok": True,
        "year": year,
        "month": month,
        "timezone": "Asia/Shanghai",
        "days": days,
        "summary": {
            "message_count": sum(item["message_count"] for item in days),
            "character_count": sum(item["character_count"] for item in days),
            "active_days": sum(1 for item in days if item["message_count"] > 0),
            "max_daily_character_count": max((item["character_count"] for item in days), default=0),
        },
    }


@router.post("/sync")
async def sync_daily_signal(
    payload: DailySignalImport,
    db: AsyncSession = Depends(get_db),
):
    signal = await _upsert_signal(db, payload)
    await _refresh_weather_and_guide(db, signal, payload)
    await db.commit()
    await db.refresh(signal)
    return {"ok": True, "signal": serialize_signal(signal)}


@router.post("/import")
async def import_daily_signal(
    payload: DailySignalImport,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_signal_key),
):
    signal = await _upsert_signal(db, payload)
    await db.commit()
    await db.refresh(signal)
    return {"ok": True, "signal": serialize_signal(signal)}


@router.post("/background-import")
async def background_import_daily_signal(
    payload: DailySignalImport,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_device_signal_key),
):
    today = datetime.now(BEIJING_ZONE).date()
    if payload.date < today - timedelta(days=7) or payload.date > today:
        raise HTTPException(status_code=400, detail="Background import date is outside the allowed window")
    signal = await _upsert_signal(db, payload)
    await db.commit()
    await db.refresh(signal)
    print(f"[daily_signals_background_import] date={payload.date.isoformat()}")
    return {"ok": True, "signal": serialize_signal(signal)}
