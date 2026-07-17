#!/usr/bin/env python3
"""Sora database restore tool.

Default: restore to a temporary database and verify, without touching production.
Pass --apply to overwrite the production database (requires service stop).

Usage:
    sora-restore.py <dump-file>            # dry-run into sora_restore_test
    sora-restore.py <dump-file> --apply    # overwrite production sora_db
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse


ENV_PATH = Path("/root/sora/backend/.env")
TEST_DB = "sora_restore_test"

IMPORTANT_TABLES = [
    "conversations",
    "messages",
    "memories",
    "moments",
    "projects",
    "project_files",
    "diary",
    "app_settings",
    "sessions",
    "push_subscriptions",
]


def read_db_url() -> str:
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("DATABASE_URL="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("DATABASE_URL not found in .env")


def parse_db_url(raw: str) -> tuple[str, str]:
    """Return (dbname, sync_url_without_db)."""
    url = raw.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(url)
    dbname = unquote(parsed.path.lstrip("/"))
    base = url.rsplit("/", 1)[0]
    return dbname, base


def _sanitize_cmd(cmd: list[str]) -> str:
    import re
    parts = []
    for c in cmd[:6]:
        parts.append(re.sub(r"://[^@]+@", "://***@", c))
    return " ".join(parts) + ("..." if len(cmd) > 6 else "")


def run(cmd: list[str], check: bool = True, **kwargs) -> subprocess.CompletedProcess:
    print(f"  $ {_sanitize_cmd(cmd)}")
    return subprocess.run(cmd, check=check, **kwargs)


def verify_dump(dump_path: Path) -> None:
    print(f"\n[1/5] Verifying dump integrity: {dump_path.name}")
    sha_path = dump_path.with_suffix(dump_path.suffix + ".sha256")
    if sha_path.exists():
        result = run(
            ["/usr/bin/sha256sum", "--check", sha_path.name],
            cwd=dump_path.parent,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            print("  Checksum OK")
        else:
            print(f"  WARNING: checksum mismatch!\n  {result.stdout.strip()}")
            resp = input("  Continue anyway? [y/N] ").strip().lower()
            if resp != "y":
                sys.exit(1)
    else:
        print("  No .sha256 file found, skipping checksum")

    run(
        ["/usr/bin/pg_restore", "--list", str(dump_path)],
        stdout=subprocess.DEVNULL,
    )
    print("  Dump format OK (pg_restore --list passed)")


def _psql_as_postgres(sql: str, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["/usr/sbin/runuser", "--user", "postgres", "--", "psql", "-c", sql]
    return run(cmd, check=check)


def create_test_db(base_url: str) -> None:
    print(f"\n[2/5] Creating temporary database: {TEST_DB}")
    _psql_as_postgres(f"DROP DATABASE IF EXISTS {TEST_DB}", check=False)
    _psql_as_postgres(f"CREATE DATABASE {TEST_DB}")
    _psql_as_postgres(f"GRANT ALL PRIVILEGES ON DATABASE {TEST_DB} TO sora_user")
    print(f"  {TEST_DB} created")


def restore_to_db(dump_path: Path, dbname: str) -> None:
    print(f"\n[3/5] Restoring dump into {dbname}...")
    tmp_copy = Path(f"/tmp/sora-restore-{dump_path.name}")
    subprocess.run(["cp", str(dump_path), str(tmp_copy)], check=True)
    subprocess.run(["chmod", "644", str(tmp_copy)], check=True)
    try:
        result = run(
            [
                "/usr/sbin/runuser", "--user", "postgres", "--",
                "/usr/bin/pg_restore",
                "--dbname", dbname,
                "--no-owner",
                "--no-privileges",
                "--clean",
                "--if-exists",
                str(tmp_copy),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
    finally:
        tmp_copy.unlink(missing_ok=True)
    if result.returncode != 0 and result.stderr:
        errors = [
            line for line in result.stderr.splitlines()
            if "ERROR" in line and "does not exist" not in line
        ]
        if errors:
            print(f"  WARNING: pg_restore had errors:")
            for e in errors[:10]:
                print(f"    {e}")
        else:
            print("  Restore completed (minor warnings only)")
    else:
        print("  Restore completed cleanly")


def _count_table(dbname: str, table: str) -> int:
    result = subprocess.run(
        ["/usr/sbin/runuser", "--user", "postgres", "--",
         "psql", "-d", dbname, "-t", "-A", "-c", f"SELECT COUNT(*) FROM {table}"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip().isdigit():
        return int(result.stdout.strip())
    return -1


def verify_tables(dbname: str) -> dict[str, int]:
    print(f"\n[4/5] Verifying restored data...")
    counts: dict[str, int] = {}
    for table in IMPORTANT_TABLES:
        count = _count_table(dbname, table)
        counts[table] = count
        if count >= 0:
            print(f"  {table}: {count} rows")
        else:
            print(f"  {table}: MISSING or ERROR")

    return counts


def cleanup_test_db(base_url: str) -> None:
    print(f"\n[5/5] Cleaning up temporary database...")
    _psql_as_postgres(f"DROP DATABASE IF EXISTS {TEST_DB}", check=False)
    print(f"  {TEST_DB} dropped")


def compare_with_production(test_counts: dict[str, int], prod_db: str) -> None:
    print("\n--- Production comparison ---")
    for table, test_count in test_counts.items():
        prod_count = _count_table(prod_db, table)
        if prod_count >= 0:
            diff = test_count - prod_count
            marker = "" if diff == 0 else f" ({'+' if diff > 0 else ''}{diff})"
            print(f"  {table}: backup={test_count}  production={prod_count}{marker}")
        else:
            print(f"  {table}: backup={test_count}  production=ERROR")


def apply_to_production(dump_path: Path, prod_db: str, base_url: str) -> None:
    print("\n=== APPLYING TO PRODUCTION ===")
    print("This will OVERWRITE the production database.")
    resp = input("Type 'yes' to confirm: ").strip()
    if resp != "yes":
        print("Aborted.")
        sys.exit(0)

    print("\nStopping sora-backend...")
    subprocess.run(["systemctl", "stop", "sora-backend.service"], check=True)
    print("Stopping sora-mcp-oauth...")
    subprocess.run(["systemctl", "stop", "sora-mcp-oauth.service"], check=True)

    try:
        restore_to_db(dump_path, prod_db)
        counts = verify_tables(prod_db)

        zero_tables = [t for t, c in counts.items() if c == 0 or c == -1]
        if zero_tables:
            print(f"\n  WARNING: These tables are empty or missing: {zero_tables}")
            resp = input("  Continue starting services? [y/N] ").strip().lower()
            if resp != "y":
                print("  Services left stopped. Fix manually, then:")
                print("    systemctl start sora-backend sora-mcp-oauth")
                sys.exit(1)
    finally:
        print("\nStarting sora-backend...")
        subprocess.run(["systemctl", "start", "sora-backend.service"], check=True)
        print("Starting sora-mcp-oauth...")
        subprocess.run(["systemctl", "start", "sora-mcp-oauth.service"], check=True)
        print("Services restarted.")


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)

    dump_path = Path(sys.argv[1])
    apply_mode = "--apply" in sys.argv

    if not dump_path.exists():
        print(f"Error: dump file not found: {dump_path}")
        sys.exit(1)

    raw_url = read_db_url()
    prod_db, base_url = parse_db_url(raw_url)

    print(f"Dump file:   {dump_path}")
    print(f"Dump size:   {dump_path.stat().st_size / 1024 / 1024:.1f} MB")
    print(f"Production:  {prod_db}")
    print(f"Mode:        {'APPLY (overwrite production)' if apply_mode else 'DRY-RUN (temporary database)'}")

    verify_dump(dump_path)

    if apply_mode:
        apply_to_production(dump_path, prod_db, base_url)
    else:
        create_test_db(base_url)
        try:
            restore_to_db(dump_path, TEST_DB)
            counts = verify_tables(TEST_DB)
            compare_with_production(counts, prod_db)
        finally:
            cleanup_test_db(base_url)

    print("\nDone.")


if __name__ == "__main__":
    main()
