"""Persist diary jobs and enforce chapter identity.

Revision ID: 20260717_01
Revises: None
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20260717_01"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "diary_generation_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_key", sa.String(length=255), nullable=False),
        sa.Column("entry_type", sa.String(length=20), nullable=False),
        sa.Column("offset", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("entry", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_diary_generation_tasks_client_key", "diary_generation_tasks", ["client_key"])
    op.create_index("ix_diary_generation_tasks_status", "diary_generation_tasks", ["status"])
    op.create_index("ix_diary_generation_tasks_created_at", "diary_generation_tasks", ["created_at"])

    op.drop_index("ix_book_chapters_book_chapter", table_name="book_chapters")
    op.create_unique_constraint(
        "uq_book_chapters_book_chapter",
        "book_chapters",
        ["book_id", "chapter_index"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_book_chapters_book_chapter", "book_chapters", type_="unique")
    op.create_index(
        "ix_book_chapters_book_chapter",
        "book_chapters",
        ["book_id", "chapter_index"],
        unique=False,
    )
    op.drop_index("ix_diary_generation_tasks_created_at", table_name="diary_generation_tasks")
    op.drop_index("ix_diary_generation_tasks_status", table_name="diary_generation_tasks")
    op.drop_index("ix_diary_generation_tasks_client_key", table_name="diary_generation_tasks")
    op.drop_table("diary_generation_tasks")
