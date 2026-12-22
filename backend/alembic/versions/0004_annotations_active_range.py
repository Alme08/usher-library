"""Replace annotations range unique constraint with active-only partial unique index.

Revision ID: 0004_annotations_active_range
Revises: 0003_users_styles_audit
Create Date: 2026-12-21 00:00:00.000000

Allows a reader who soft-deleted an annotation to create a fresh annotation on
the exact same UTF-16 range without reviving historical rows or mixing future
comment threads, while preserving uniqueness across active rows.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0004_annotations_active_range"
down_revision: str | None = "0003_users_styles_audit"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Drop unconditional unique constraint and create active-only partial unique index."""
    op.drop_constraint(
        "uq_annotations_paragraph_user_range",
        "annotations",
        type_="unique",
    )
    op.create_index(
        "uq_annotations_active_paragraph_user_range",
        "annotations",
        ["paragraph_id", "user_id", "start_offset", "end_offset"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    """Restore the unconditional unique constraint on annotations range."""
    op.drop_index("uq_annotations_active_paragraph_user_range", table_name="annotations")
    op.create_unique_constraint(
        "uq_annotations_paragraph_user_range",
        "annotations",
        ["paragraph_id", "user_id", "start_offset", "end_offset"],
    )
