"""Platform upgrade: durable analytics outbox/DLQ, rollups, auth tokens, API keys,
custom domains, abuse reports, blocklist, audit logs, link metadata & optimistic concurrency.

Strictly additive & non-destructive (preserves all existing rows and columns).

Revision ID: 20261221_0004
Revises: 20261221_0003
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261221_0004"
down_revision: str | None = "20261221_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    false_expr = sa.text("false") if is_pg else sa.text("0")
    true_expr = sa.text("true") if is_pg else sa.text("1")

    # --- New tables ---
    op.create_table(
        "custom_domains",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("verification_token", sa.String(length=64), nullable=False),
        sa.Column("is_verified", sa.Boolean(), server_default=false_expr, nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=true_expr, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("domain", name="uq_custom_domains_domain"),
    )
    op.create_index("ix_custom_domains_owner", "custom_domains", ["owner_id"])

    op.create_table(
        "click_rollups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("link_id", sa.Integer(), sa.ForeignKey("links.id", ondelete="CASCADE"), nullable=False),
        sa.Column("bucket_hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column("clicks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unique_visitors", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("link_id", "bucket_hour", name="uq_click_rollups_link_bucket"),
    )
    op.create_index("ix_click_rollups_bucket_hour", "click_rollups", ["bucket_hour"])

    op.create_table(
        "analytics_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("link_id", sa.Integer(), nullable=True),
        sa.Column("short_code", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_analytics_outbox_status_retry", "analytics_outbox", ["status", "next_retry_at"])
    op.create_index("ix_analytics_outbox_created_at", "analytics_outbox", ["created_at"])

    op.create_table(
        "analytics_dead_letters",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("short_code", sa.String(length=32), nullable=False),
        sa.Column("source_backend", sa.String(length=24), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_analytics_dlq_failed_at", "analytics_dead_letters", ["failed_at"])

    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("jti", sa.String(length=64), nullable=False, unique=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_password_reset_tokens_user_id", "password_reset_tokens", ["user_id"])

    op.create_table(
        "email_verification_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_email_verification_tokens_user_id", "email_verification_tokens", ["user_id"])

    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("scopes", sa.String(length=255), nullable=False, server_default="links:read,links:write,analytics:read"),
        sa.Column("rate_limit_per_minute", sa.Integer(), nullable=False, server_default="120"),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_api_keys_user_id", "api_keys", ["user_id"])

    op.create_table(
        "abuse_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("link_id", sa.Integer(), sa.ForeignKey("links.id", ondelete="SET NULL"), nullable=True),
        sa.Column("short_code", sa.String(length=32), nullable=False),
        sa.Column("reporter_ip_hash", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column("resolved_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_abuse_reports_short_code", "abuse_reports", ["short_code"])
    op.create_index("ix_abuse_reports_status_created", "abuse_reports", ["status", "created_at"])

    op.create_table(
        "blocked_domains",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("domain", sa.String(length=253), nullable=False, unique=True),
        sa.Column("reason", sa.String(length=255), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])

    # --- Additive columns on existing tables (batch mode keeps SQLite happy) ---
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("role", sa.String(length=20), server_default="user", nullable=False))
        batch.add_column(sa.Column("is_verified", sa.Boolean(), server_default=false_expr, nullable=False))
        batch.add_column(sa.Column("max_links", sa.Integer(), server_default="10000", nullable=False))
        batch.add_column(sa.Column("api_quota_per_minute", sa.Integer(), server_default="120", nullable=False))

    with op.batch_alter_table("links") as batch:
        batch.add_column(sa.Column("domain_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("title", sa.String(length=200), nullable=True))
        batch.add_column(sa.Column("description", sa.String(length=500), nullable=True))
        batch.add_column(sa.Column("tags", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("password_hash", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("idempotency_key", sa.String(length=128), nullable=True))
        batch.add_column(sa.Column("version", sa.Integer(), server_default="1", nullable=False))
        batch.add_column(sa.Column("flagged_abuse", sa.Boolean(), server_default=false_expr, nullable=False))
        batch.create_unique_constraint("uq_links_owner_idempotency_key", ["owner_id", "idempotency_key"])
        batch.create_index("ix_links_owner_active", ["owner_id", "is_active"])
        if is_pg:
            batch.create_foreign_key(
                "fk_links_domain_id",
                "custom_domains",
                ["domain_id"],
                ["id"],
                ondelete="SET NULL",
            )

    with op.batch_alter_table("click_events") as batch:
        batch.add_column(sa.Column("event_id", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("ip_hash", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("referrer_domain", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("browser", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("os", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("device_type", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("country", sa.String(length=8), nullable=True))
        batch.create_unique_constraint("uq_click_events_event_id", ["event_id"])
        batch.create_index("ix_click_events_link_device", ["link_id", "device_type"])


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    with op.batch_alter_table("click_events") as batch:
        batch.drop_index("ix_click_events_link_device")
        batch.drop_constraint("uq_click_events_event_id", type_="unique")
        for col in ("country", "device_type", "os", "browser", "referrer_domain", "ip_hash", "event_id"):
            batch.drop_column(col)

    with op.batch_alter_table("links") as batch:
        if is_pg:
            batch.drop_constraint("fk_links_domain_id", type_="foreignkey")
        batch.drop_index("ix_links_owner_active")
        batch.drop_constraint("uq_links_owner_idempotency_key", type_="unique")
        for col in (
            "flagged_abuse",
            "version",
            "idempotency_key",
            "password_hash",
            "tags",
            "description",
            "title",
            "domain_id",
        ):
            batch.drop_column(col)

    with op.batch_alter_table("users") as batch:
        for col in ("api_quota_per_minute", "max_links", "is_verified", "role"):
            batch.drop_column(col)

    for tbl in (
        "audit_logs",
        "blocked_domains",
        "abuse_reports",
        "api_keys",
        "email_verification_tokens",
        "password_reset_tokens",
        "refresh_tokens",
        "analytics_dead_letters",
        "analytics_outbox",
        "click_rollups",
        "custom_domains",
    ):
        op.drop_table(tbl)
