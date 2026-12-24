"""Add scalability indexes for expiration cleanup and time-series click queries.

Revision ID: 20261221_0002
Revises: 20260629_0001
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261221_0002"
down_revision: str | None = "20260629_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_links_expires_at", "links", ["expires_at"], unique=False)
    op.create_index("ix_click_events_occurred_at", "click_events", ["occurred_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_click_events_occurred_at", table_name="click_events")
    op.drop_index("ix_links_expires_at", table_name="links")
