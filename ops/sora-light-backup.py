#!/usr/bin/env python3
from __future__ import annotations

import fcntl
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse


ROOT = Path("/root/sora/light_backups")
DATABASE_DIR = ROOT / "database"
SOURCE_DIR = ROOT / "source"
LOCK_PATH = ROOT / ".backup.lock"
DATABASE_KEEP = 3
SOURCE_KEEP = 2


def rotate(directory: Path, pattern: str, keep: int) -> None:
    files = sorted(
        directory.glob(pattern),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for path in files[keep:]:
        path.unlink(missing_ok=True)
        checksum = path.with_suffix(path.suffix + ".sha256")
        checksum.unlink(missing_ok=True)


def write_checksum(path: Path) -> None:
    result = subprocess.run(
        ["/usr/bin/sha256sum", path.name],
        cwd=path.parent,
        check=True,
        capture_output=True,
        text=True,
    )
    checksum_path = path.with_suffix(path.suffix + ".sha256")
    checksum_path.write_text(result.stdout, encoding="utf-8")
    os.chmod(checksum_path, 0o600)


def database_backup(timestamp: str) -> Path:
    raw_url = os.environ.get("DATABASE_URL", "").strip()
    if not raw_url:
        raise RuntimeError("DATABASE_URL is missing")
    parsed = urlparse(raw_url.replace("postgresql+asyncpg://", "postgresql://", 1))
    if parsed.scheme not in {"postgresql", "postgres"} or not parsed.path:
        raise RuntimeError("DATABASE_URL is not a PostgreSQL URL")

    DATABASE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(DATABASE_DIR, 0o700)
    final_path = DATABASE_DIR / f"sora-db-{timestamp}.dump"
    temp_path = final_path.with_suffix(".dump.tmp")
    temp_path.unlink(missing_ok=True)
    command = [
        "/usr/sbin/runuser",
        "--user",
        "postgres",
        "--",
        "/usr/bin/pg_dump",
        "--format=custom",
        "--compress=9",
        "--no-owner",
        "--no-privileges",
        unquote(parsed.path.lstrip("/")),
    ]
    try:
        with temp_path.open("wb") as output:
            subprocess.run(command, check=True, stdout=output)
        subprocess.run(
            ["/usr/bin/pg_restore", "--list", str(temp_path)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    os.chmod(temp_path, 0o600)
    temp_path.replace(final_path)
    write_checksum(final_path)
    rotate(DATABASE_DIR, "sora-db-*.dump", DATABASE_KEEP)
    return final_path


def source_backup(timestamp: str) -> Path:
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(SOURCE_DIR, 0o700)
    final_path = SOURCE_DIR / f"sora-source-{timestamp}.tar.gz"
    temp_path = final_path.with_suffix(".tar.gz.tmp")
    temp_path.unlink(missing_ok=True)
    include_paths = [
        "root/sora/backend/app",
        "root/sora/backend/migrations",
        "root/sora/backend/docs",
        "root/sora/backend/scripts",
        "root/sora/backend/requirements.txt",
        "root/sora/backend/alembic.ini",
        "root/sora/backend/.env",
        "root/sora/frontend/src",
        "root/sora/frontend/public",
        "root/sora/frontend/scripts",
        "root/sora/frontend/package.json",
        "root/sora/frontend/package-lock.json",
        "root/sora/frontend/index.html",
        "root/sora/frontend/eslint.config.js",
        "root/sora/frontend/tsconfig.app.json",
        "root/sora/frontend/tsconfig.json",
        "root/sora/frontend/tsconfig.node.json",
        "root/sora/frontend/vite.config.ts",
        "root/sora/frontend/capacitor.config.ts",
        "root/sora/frontend/.env.local",
        "root/sora/frontend/.env.production",
        "root/sora/frontend/android/app/src",
        "root/sora/frontend/android/gradle",
        "root/sora/frontend/android/app/build.gradle",
        "root/sora/frontend/android/app/capacitor.build.gradle",
        "root/sora/frontend/android/app/proguard-rules.pro",
        "root/sora/frontend/android/build.gradle",
        "root/sora/frontend/android/capacitor-cordova-android-plugins/build.gradle",
        "root/sora/frontend/android/capacitor-cordova-android-plugins/cordova.variables.gradle",
        "root/sora/frontend/android/capacitor.settings.gradle",
        "root/sora/frontend/android/gradle.properties",
        "root/sora/frontend/android/gradlew",
        "root/sora/frontend/android/gradlew.bat",
        "root/sora/frontend/android/settings.gradle",
        "root/sora/frontend/android/variables.gradle",
        "root/sora/scripts/sora-light-backup.py",
        "root/sora/scripts/sora-healthcheck.py",
        "etc/nginx/sites-available/sora",
        "etc/systemd/system/sora-backend.service",
        "etc/systemd/system/sora-mcp-memory.service",
        "etc/systemd/system/sora-mcp-oauth.service",
        "etc/systemd/system/sora-db-backup.service",
        "etc/systemd/system/sora-db-backup.timer",
        "etc/systemd/system/sora-source-backup.service",
        "etc/systemd/system/sora-source-backup.timer",
        "etc/systemd/system/sora-healthcheck.service",
        "etc/systemd/system/sora-healthcheck.timer",
        "etc/systemd/journald.conf.d/sora-storage.conf",
        "etc/logrotate.d/btmp",
    ]
    include_paths = [item for item in include_paths if Path("/" + item).exists()]
    command = [
        "/usr/bin/tar",
        "--create",
        "--gzip",
        "--file",
        str(temp_path),
        "--directory",
        "/",
        "--exclude=*.bak*",
        "--exclude=*.before_*",
        "--exclude=__pycache__",
        "--exclude=*.pyc",
        "--exclude=.git",
        "--exclude=*/build",
        "--exclude=*/.gradle",
        "--exclude=*/local.properties",
        *include_paths,
    ]
    try:
        subprocess.run(command, check=True)
        subprocess.run(
            ["/usr/bin/tar", "--list", "--file", str(temp_path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    os.chmod(temp_path, 0o600)
    temp_path.replace(final_path)
    write_checksum(final_path)
    rotate(SOURCE_DIR, "sora-source-*.tar.gz", SOURCE_KEEP)
    return final_path


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in {"database", "source"}:
        raise SystemExit("usage: sora-light-backup.py database|source")
    ROOT.mkdir(parents=True, exist_ok=True)
    os.chmod(ROOT, 0o700)
    with LOCK_PATH.open("w", encoding="utf-8") as lock_file:
        os.chmod(LOCK_PATH, 0o600)
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        output = (
            database_backup(timestamp)
            if sys.argv[1] == "database"
            else source_backup(timestamp)
        )
        print(f"[sora-light-backup] created {output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        raise SystemExit("[sora-light-backup] another backup is already running")
