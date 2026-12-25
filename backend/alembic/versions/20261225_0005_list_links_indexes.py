"""Add composite DESC and partial covering indexes for link listing queries.

Addresses Run #9 PostgreSQL 16 EXPLAIN finding on 100K rows:
  - `SELECT id, short_code FROM links WHERE is_active = true ORDER BY created_at DESC LIMIT 20`
    executed a full `Seq Scan on links` (100,051 rows, 1,338 buffer hits, 26.526 ms).
  - Owner-scoped `GET /api/links` and keyset pagination order by `(created_at DESC, id DESC)`
    and optionally filter on `is_active`; existing `(owner_id, created_at)` and
    `(owner_id, is_active)` lack matching DESC sort columns and `id` tie-breaker.

Strictly additive & reversible (preserves all existing rows and indexes).

Revision ID: 20261225_0005
Revises: 20261221_0004
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261225_0005"
down_revision: str | None = "20261221_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    op.create_index(
        "ix_links_owner_created_id_desc",
        "links",
        ["owner_id", sa.desc("created_at"), sa.desc("id")],
        unique=False,
    )
    op.create_index(
        "ix_links_owner_active_created_id_desc",
        "links",
        ["owner_id", "is_active", sa.desc("created_at"), sa.desc("id")],
        unique=False,
    )
    if is_pg:
        op.create_index(
            "ix_links_active_created_id_desc",
            "links",
            [sa.desc("created_at"), sa.desc("id")],
            unique=False,
            postgresql_where=sa.text("is_active = true"),
            postgresql_include=["short_code"],
        )
    else:
        op.create_index(
            "ix_links_active_created_id_desc",
            "links",
            [sa.desc("created_at"), sa.desc("id")],
            unique=False,
        )


def downgrade() -> None:
    op.drop_index("ix_links_active_created_id_desc", table_name="links")
    op.drop_index("ix_links_owner_active_created_id_desc", table_name="links")
    op.drop_index("ix_links_owner_created_id_desc", table_name="links")
