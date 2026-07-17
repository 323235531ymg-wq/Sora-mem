#!/usr/bin/env python3
"""Send a push alert when a backup unit fails.

Called by systemd OnFailure= with the failed unit name as $1.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def send_push(title: str, body: str) -> None:
    env_path = Path("/root/sora/backend/.env")
    db_url = ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("DATABASE_URL="):
            db_url = line.split("=", 1)[1].strip()
            break
    if not db_url:
        print("[backup-alert] DATABASE_URL not found", file=sys.stderr)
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
            print("[backup-alert] VAPID private key not found", file=sys.stderr)
            return
        vapid_pem = row[0]

        cur.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions")
        subscriptions = cur.fetchall()
    finally:
        conn.close()

    if not subscriptions:
        print("[backup-alert] No push subscriptions", file=sys.stderr)
        return

    from py_vapid import Vapid
    from pywebpush import webpush, WebPushException
    vapid_key = Vapid.from_pem(vapid_pem.encode())

    payload = json.dumps({
        "title": title,
        "body": body,
        "tag": "sora-backup-alert",
        "renotify": True,
    })
    vapid_claims = {"sub": f"mailto:{os.environ.get('ALERT_EMAIL', 'you@example.com')}"}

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
            print(f"[backup-alert] Push sent to {endpoint[:60]}...")
        except WebPushException as e:
            if "410" in str(e) or "404" in str(e):
                print(f"[backup-alert] Subscription expired: {endpoint[:60]}...", file=sys.stderr)
            else:
                print(f"[backup-alert] Push failed: {e}", file=sys.stderr)
        except Exception as e:
            print(f"[backup-alert] Push error: {e}", file=sys.stderr)


def main() -> None:
    unit_name = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    print(f"[backup-alert] Unit failed: {unit_name}")
    try:
        send_push(
            title="Sora 备份失败",
            body=f"单元 {unit_name} 执行失败，请检查",
        )
    except Exception as e:
        print(f"[backup-alert] Could not send alert: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
