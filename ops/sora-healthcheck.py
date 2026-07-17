#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen


DATABASE_BACKUPS = Path("/root/sora/light_backups/database")
SOURCE_BACKUPS = Path("/root/sora/light_backups/source")
ALERT_STATE_FILE = Path("/root/sora/data/healthcheck_alert_state.json")
ALERT_COOLDOWN_SECONDS = 3600


def newest_age_hours(directory: Path, pattern: str) -> float | None:
    files = list(directory.glob(pattern))
    if not files:
        return None
    newest = max(path.stat().st_mtime for path in files)
    return (datetime.now(timezone.utc).timestamp() - newest) / 3600


def command_ok(command: list[str]) -> bool:
    return subprocess.run(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0


def url_ok(url: str, timeout: float = 5) -> bool:
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def _load_alert_state() -> dict:
    try:
        return json.loads(ALERT_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_alert_state(state: dict) -> None:
    ALERT_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    ALERT_STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _should_alert(failures: list[str], warnings: list[str]) -> bool:
    if not failures and not warnings:
        return False

    now = datetime.now(timezone.utc).timestamp()
    state = _load_alert_state()
    last_alert_time = state.get("last_alert_time", 0)
    last_failures = set(state.get("last_failures", []))
    current_issues = set(failures + warnings)

    new_issues = current_issues - last_failures
    if new_issues:
        return True

    if now - last_alert_time >= ALERT_COOLDOWN_SECONDS:
        return True

    return False


def _record_alert(failures: list[str], warnings: list[str]) -> None:
    _save_alert_state({
        "last_alert_time": datetime.now(timezone.utc).timestamp(),
        "last_failures": failures + warnings,
        "last_alert_at": datetime.now(timezone.utc).isoformat(),
    })


def _record_recovery(state: dict) -> None:
    if state.get("last_failures"):
        _save_alert_state({
            "last_alert_time": 0,
            "last_failures": [],
            "recovered_at": datetime.now(timezone.utc).isoformat(),
        })


def _send_push_alert(title: str, body: str) -> None:
    try:
        env_path = Path("/root/sora/backend/.env")
        db_url = ""
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("DATABASE_URL="):
                db_url = line.split("=", 1)[1].strip()
                break
        if not db_url:
            print("[healthcheck-alert] DATABASE_URL not found", file=sys.stderr)
            return

        sync_url = db_url.replace("postgresql+asyncpg://", "postgresql://", 1)

        import psycopg2
        conn = psycopg2.connect(sync_url)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT value FROM app_settings WHERE key = %s",
                ("vapid_private_key",),
            )
            row = cur.fetchone()
            if not row:
                print("[healthcheck-alert] VAPID private key not found", file=sys.stderr)
                return
            vapid_pem = row[0]

            cur.execute(
                "SELECT endpoint, p256dh, auth FROM push_subscriptions"
            )
            subscriptions = cur.fetchall()
        finally:
            conn.close()

        if not subscriptions:
            print("[healthcheck-alert] No push subscriptions found", file=sys.stderr)
            return

        from py_vapid import Vapid
        from pywebpush import webpush, WebPushException
        vapid_key = Vapid.from_pem(vapid_pem.encode())

        payload = json.dumps({
            "title": title,
            "body": body,
            "tag": "sora-healthcheck",
            "renotify": True,
        })

        vapid_claims = {"sub": f"mailto:{os.environ.get('ALERT_EMAIL', 'you@example.com')}"}
        expired_endpoints = []

        for endpoint, p256dh, auth_key in subscriptions:
            try:
                webpush(
                    subscription_info={
                        "endpoint": endpoint,
                        "keys": {"p256dh": p256dh, "auth": auth_key},
                    },
                    data=payload,
                    vapid_private_key=vapid_key,
                    vapid_claims=vapid_claims,
                )
                print(f"[healthcheck-alert] Push sent to {endpoint[:60]}...")
            except WebPushException as e:
                if "410" in str(e) or "404" in str(e):
                    expired_endpoints.append(endpoint)
                    print(f"[healthcheck-alert] Subscription expired, will remove: {endpoint[:60]}...")
                else:
                    print(f"[healthcheck-alert] Push failed: {e}", file=sys.stderr)
            except Exception as e:
                print(f"[healthcheck-alert] Push error: {e}", file=sys.stderr)

        if expired_endpoints:
            try:
                conn2 = psycopg2.connect(sync_url)
                cur2 = conn2.cursor()
                for ep in expired_endpoints:
                    cur2.execute("DELETE FROM push_subscriptions WHERE endpoint = %s", (ep,))
                conn2.commit()
                conn2.close()
                print(f"[healthcheck-alert] Removed {len(expired_endpoints)} expired subscriptions")
            except Exception as e:
                print(f"[healthcheck-alert] Failed to clean expired subs: {e}", file=sys.stderr)

    except ImportError as e:
        print(f"[healthcheck-alert] Missing dependency: {e}", file=sys.stderr)
    except Exception as e:
        print(f"[healthcheck-alert] Alert sending failed: {e}", file=sys.stderr)


def main() -> int:
    checks: dict[str, dict[str, object]] = {}
    failures: list[str] = []
    warnings: list[str] = []

    service_names = [
        "sora-backend.service",
        "sora-mcp-oauth.service",
        "nginx.service",
        "postgresql.service",
        "sora-db-backup.timer",
        "sora-source-backup.timer",
    ]
    inactive = [
        name
        for name in service_names
        if not command_ok(["/usr/bin/systemctl", "is-active", "--quiet", name])
    ]
    checks["services"] = {"status": "ok" if not inactive else "error", "inactive": inactive}
    if inactive:
        failures.append("inactive services or timers")

    backend_ok = url_ok("http://127.0.0.1:8000/health/ready")
    checks["backend"] = {"status": "ok" if backend_ok else "error"}
    if not backend_ok:
        failures.append("backend readiness")

    public_ok = command_ok(
        [
            "/usr/bin/curl",
            "--fail",
            "--silent",
            "--show-error",
            "--max-time",
            "8",
            "--resolve",
            f"{os.environ.get('PUBLIC_DOMAIN', 'your-domain.example')}:443:127.0.0.1",
            f"https://{os.environ.get('PUBLIC_DOMAIN', 'your-domain.example')}/",
            "--output",
            "/dev/null",
        ]
    )
    checks["public_https"] = {"status": "ok" if public_ok else "error"}
    if not public_ok:
        failures.append("public HTTPS through nginx")

    mcp_ok = url_ok("http://127.0.0.1:8011/.well-known/oauth-authorization-server")
    checks["mcp_oauth"] = {"status": "ok" if mcp_ok else "error"}
    if not mcp_ok:
        failures.append("MCP OAuth metadata")

    postgres_ok = command_ok(["/usr/bin/pg_isready", "--quiet"])
    checks["postgres"] = {"status": "ok" if postgres_ok else "error"}
    if not postgres_ok:
        failures.append("PostgreSQL readiness")

    disk = shutil.disk_usage("/")
    used_percent = (disk.total - disk.free) / disk.total * 100
    disk_critical = used_percent >= 92 or disk.free < 1024**3
    disk_warning = used_percent >= 85 or disk.free < 3 * 1024**3
    checks["disk"] = {
        "status": "error" if disk_critical else ("warning" if disk_warning else "ok"),
        "used_percent": round(used_percent, 1),
        "free_gb": round(disk.free / 1024**3, 1),
    }
    if disk_critical:
        failures.append("disk critically full")
    elif disk_warning:
        warnings.append("disk space low")

    backup_specs = [
        ("database_backup", DATABASE_BACKUPS, "sora-db-*.dump", 36),
        ("source_backup", SOURCE_BACKUPS, "sora-source-*.tar.gz", 8 * 24),
    ]
    for name, directory, pattern, max_age in backup_specs:
        age = newest_age_hours(directory, pattern)
        ok = age is not None and age <= max_age
        checks[name] = {
            "status": "ok" if ok else "error",
            "age_hours": round(age, 1) if age is not None else None,
            "max_age_hours": max_age,
        }
        if not ok:
            failures.append(name.replace("_", " "))

    report = {
        "status": "unhealthy" if failures else ("warning" if warnings else "healthy"),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "failures": failures,
        "warnings": warnings,
    }
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))

    alert_state = _load_alert_state()
    if failures or warnings:
        if _should_alert(failures, warnings):
            issue_list = ", ".join(failures + warnings)
            _send_push_alert(
                title="Sora 健康告警",
                body=f"检测到问题: {issue_list}",
            )
            _record_alert(failures, warnings)
    else:
        _record_recovery(alert_state)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
