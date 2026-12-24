"""Add composite active/expiration and owner/clicks indexes for worker and analytics.

Revision ID: 20261221_0003
Revises: 20261221_0002
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261221_0003"
down_revision: str | None = "20261221_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_links_is_active_expires_at", "links", ["is_active", "expires_at"], unique=False)
    op.create_index("ix_links_owner_clicks", "links", ["owner_id", "clicks"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_links_owner_clicks", table_name="links")
    op.drop_index("ix_links_is_active_expires_at", table_name="links")
