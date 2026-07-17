from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import getpass
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select

from app.auth.security import hash_password, normalize_email
from app.database import AsyncSessionLocal
from app.models.auth import User


async def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python scripts/create_first_user.py email@example.com")
        return 2

    email = normalize_email(sys.argv[1])
    password = getpass.getpass("Password: ")
    password_confirm = getpass.getpass("Confirm password: ")

    if password != password_confirm:
        print("Passwords do not match")
        return 1

    if len(password) < 9:
        print("Password must be at least 9 characters")
        return 1

    async with AsyncSessionLocal() as db:
        existing = await db.execute(select(User).where(User.email == email))
        if existing.scalar_one_or_none():
            print(f"User already exists: {email}")
            return 1

        user = User(
            email=email,
            password_hash=hash_password(password),
            email_verified_at=datetime.now(timezone.utc),
            is_active=True,
        )
        db.add(user)
        await db.commit()
        print(f"Created user: {email}")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
