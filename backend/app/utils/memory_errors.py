import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MEMORY_ERROR_LOG_PATH = Path("data/memory_errors.jsonl")
MEMORY_ERROR_LOG_MAX_BYTES = 5 * 1024 * 1024


def log_memory_error(kind: str, detail: dict[str, Any] | None = None) -> None:
    """Append a structured memory-subsystem error so failures are visible
    without digging through backend.log. Never raises."""
    try:
        MEMORY_ERROR_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if MEMORY_ERROR_LOG_PATH.exists() and MEMORY_ERROR_LOG_PATH.stat().st_size > MEMORY_ERROR_LOG_MAX_BYTES:
            rotated = MEMORY_ERROR_LOG_PATH.with_suffix(".jsonl.old")
            MEMORY_ERROR_LOG_PATH.replace(rotated)
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "kind": kind,
            **(detail or {}),
        }
        with MEMORY_ERROR_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception as exc:
        print(f"memory error log write failed: {exc}")


def read_recent_memory_errors(hours: int = 24, limit: int = 200) -> list[dict[str, Any]]:
    if not MEMORY_ERROR_LOG_PATH.exists():
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, hours))
    errors: list[dict[str, Any]] = []
    try:
        with MEMORY_ERROR_LOG_PATH.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except Exception:
                    continue
                ts_raw = event.get("ts")
                try:
                    ts = datetime.fromisoformat(ts_raw)
                except Exception:
                    continue
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts >= cutoff:
                    errors.append(event)
    except Exception as exc:
        print(f"memory error log read failed: {exc}")
    return errors[-limit:]
