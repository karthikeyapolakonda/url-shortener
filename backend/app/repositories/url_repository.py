"""Repository layer owning all SQLAlchemy database queries and transactions."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, bindparam, case, delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    AbuseReport,
    AnalyticsDeadLetter,
    APIKey,
    AuditLog,
    BlockedDomain,
    ClickEvent,
    ClickRollup,
    CustomDomain,
    EmailVerificationToken,
    Link,
    PasswordResetToken,
    RefreshToken,
    User,
)
from ..utils.short_code import utc_now


class URLRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # --- Users ---

    async def get_user_by_email(self, email: str) -> User | None:
        result = await self.db.execute(select(User).where(User.email == email.lower()))
        return result.scalar_one_or_none()

    async def get_user_by_id(self, user_id: int) -> User | None:
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def create_user(self, *, email: str, hashed_password: str, role: str = "user") -> User:
        user = User(email=email.lower(), hashed_password=hashed_password, role=role)
        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def set_user_password(self, user_id: int, hashed_password: str) -> None:
        await self.db.execute(update(User).where(User.id == user_id).values(hashed_password=hashed_password))
        await self.db.commit()

    async def mark_user_verified(self, user_id: int) -> None:
        await self.db.execute(update(User).where(User.id == user_id).values(is_verified=True))
        await self.db.commit()

    # --- Auth tokens & API keys ---

    async def create_refresh_token(
        self,
        *,
        user_id: int,
        jti: str,
        token_hash: str,
        expires_at: datetime,
    ) -> RefreshToken:
        rt = RefreshToken(user_id=user_id, jti=jti, token_hash=token_hash, expires_at=expires_at)
        self.db.add(rt)
        await self.db.commit()
        return rt

    async def get_refresh_token_by_jti(self, jti: str) -> RefreshToken | None:
        return (await self.db.execute(select(RefreshToken).where(RefreshToken.jti == jti))).scalar_one_or_none()

    async def revoke_refresh_token(self, jti: str, *, owner_user_id: int | None = None) -> bool:
        clauses = [RefreshToken.jti == jti, RefreshToken.revoked_at.is_(None)]
        if owner_user_id is not None:
            clauses.append(RefreshToken.user_id == owner_user_id)
        res = await self.db.execute(update(RefreshToken).where(*clauses).values(revoked_at=utc_now()))
        await self.db.commit()
        return bool(res.rowcount and res.rowcount > 0)

    async def revoke_all_user_refresh_tokens(self, user_id: int) -> None:
        await self.db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=utc_now())
        )
        await self.db.commit()

    async def create_password_reset_token(self, *, user_id: int, token_hash: str, expires_at: datetime) -> None:
        self.db.add(PasswordResetToken(user_id=user_id, token_hash=token_hash, expires_at=expires_at))
        await self.db.commit()

    async def get_password_reset_token(self, token_hash: str) -> PasswordResetToken | None:
        return (
            await self.db.execute(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash))
        ).scalar_one_or_none()

    async def mark_password_reset_used(self, token_id: int) -> bool:
        res = await self.db.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.id == token_id, PasswordResetToken.used_at.is_(None))
            .values(used_at=utc_now())
        )
        await self.db.commit()
        return bool(res.rowcount and res.rowcount > 0)

    async def create_email_verification_token(self, *, user_id: int, token_hash: str, expires_at: datetime) -> None:
        self.db.add(EmailVerificationToken(user_id=user_id, token_hash=token_hash, expires_at=expires_at))
        await self.db.commit()

    async def get_email_verification_token(self, token_hash: str) -> EmailVerificationToken | None:
        return (
            await self.db.execute(select(EmailVerificationToken).where(EmailVerificationToken.token_hash == token_hash))
        ).scalar_one_or_none()

    async def mark_email_verification_used(self, token_id: int) -> bool:
        res = await self.db.execute(
            update(EmailVerificationToken)
            .where(EmailVerificationToken.id == token_id, EmailVerificationToken.used_at.is_(None))
            .values(used_at=utc_now())
        )
        await self.db.commit()
        return bool(res.rowcount and res.rowcount > 0)

    async def create_api_key(
        self,
        *,
        user_id: int,
        name: str,
        key_prefix: str,
        key_hash: str,
        scopes: str,
        rate_limit_per_minute: int,
        expires_at: datetime | None,
    ) -> APIKey:
        ak = APIKey(
            user_id=user_id,
            name=name,
            key_prefix=key_prefix,
            key_hash=key_hash,
            scopes=scopes,
            rate_limit_per_minute=rate_limit_per_minute,
            expires_at=expires_at,
        )
        self.db.add(ak)
        await self.db.commit()
        await self.db.refresh(ak)
        return ak

    async def list_api_keys(self, user_id: int) -> list[APIKey]:
        res = await self.db.execute(
            select(APIKey).where(APIKey.user_id == user_id).order_by(APIKey.id.desc())
        )
        return list(res.scalars().all())

    async def get_api_key_by_hash(self, key_hash: str) -> APIKey | None:
        return (await self.db.execute(select(APIKey).where(APIKey.key_hash == key_hash))).scalar_one_or_none()

    async def get_api_key_with_user_by_hash(self, key_hash: str) -> tuple[APIKey, User] | None:
        """Single JOIN lookup fetching APIKey and owning User together."""
        res = await self.db.execute(
            select(APIKey, User).join(User, APIKey.user_id == User.id).where(APIKey.key_hash == key_hash)
        )
        row = res.one_or_none()
        return (row[0], row[1]) if row is not None else None

    async def get_owned_api_key(self, user_id: int, key_id: int) -> APIKey | None:
        return (
            await self.db.execute(select(APIKey).where(APIKey.id == key_id, APIKey.user_id == user_id))
        ).scalar_one_or_none()

    async def revoke_api_key(self, key_id: int, *, owner_user_id: int | None = None) -> bool:
        clauses = [APIKey.id == key_id, APIKey.revoked_at.is_(None)]
        if owner_user_id is not None:
            clauses.append(APIKey.user_id == owner_user_id)
        res = await self.db.execute(update(APIKey).where(*clauses).values(revoked_at=utc_now()))
        await self.db.commit()
        return bool(res.rowcount and res.rowcount > 0)

    async def touch_api_key(self, key_id: int) -> None:
        await self.db.execute(update(APIKey).where(APIKey.id == key_id).values(last_used_at=utc_now()))
        await self.db.commit()

    # --- Custom domains ---

    async def create_custom_domain(self, *, owner_id: int, domain: str, verification_token: str) -> CustomDomain:
        cd = CustomDomain(owner_id=owner_id, domain=domain, verification_token=verification_token)
        self.db.add(cd)
        await self.db.commit()
        await self.db.refresh(cd)
        return cd

    async def list_custom_domains(self, owner_id: int) -> list[CustomDomain]:
        return list(
            (
                await self.db.execute(
                    select(CustomDomain).where(CustomDomain.owner_id == owner_id).order_by(CustomDomain.id.desc())
                )
            )
            .scalars()
            .all()
        )

    async def get_owned_custom_domain(self, owner_id: int, domain_id: int) -> CustomDomain | None:
        return (
            await self.db.execute(
                select(CustomDomain).where(CustomDomain.id == domain_id, CustomDomain.owner_id == owner_id)
            )
        ).scalar_one_or_none()

    async def find_verified_owned_domain_ids(self, owner_id: int, domain_ids: set[int]) -> set[int]:
        """Single batched ownership + verification check for bulk link creation."""
        if not domain_ids:
            return set()
        res = await self.db.execute(
            select(CustomDomain.id).where(
                CustomDomain.owner_id == owner_id,
                CustomDomain.id.in_(domain_ids),
                CustomDomain.is_verified.is_(True),
                CustomDomain.is_active.is_(True),
            )
        )
        return {int(row[0]) for row in res.all()}

    async def mark_domain_verified(self, domain_id: int) -> CustomDomain:
        await self.db.execute(
            update(CustomDomain)
            .where(CustomDomain.id == domain_id)
            .values(is_verified=True, verified_at=utc_now())
        )
        await self.db.commit()
        return (await self.db.execute(select(CustomDomain).where(CustomDomain.id == domain_id))).scalar_one()

    async def delete_custom_domain(self, domain: CustomDomain) -> None:
        await self.db.delete(domain)
        await self.db.commit()

    # --- Links ---

    async def get_link_by_code(self, short_code: str) -> Link | None:
        result = await self.db.execute(select(Link).where(Link.short_code == short_code))
        return result.scalar_one_or_none()

    async def get_redirect_target_by_code(
        self,
        short_code: str,
    ) -> tuple[int, str, str, bool, datetime | None] | None:
        """Column-projected lookup avoiding ORM hydration overhead on redirects."""
        result = await self.db.execute(
            select(
                Link.id,
                Link.short_code,
                Link.original_url,
                Link.is_active,
                Link.expires_at,
            ).where(Link.short_code == short_code)
        )
        row = result.one_or_none()
        if row is None:
            return None
        return (int(row[0]), str(row[1]), str(row[2]), bool(row[3]), row[4])

    async def get_owned_link_by_code(self, owner_id: int, short_code: str) -> Link | None:
        result = await self.db.execute(
            select(Link).where(Link.short_code == short_code, Link.owner_id == owner_id)
        )
        return result.scalar_one_or_none()

    async def get_link_by_idempotency_key(self, owner_id: int, idempotency_key: str) -> Link | None:
        result = await self.db.execute(
            select(Link).where(Link.owner_id == owner_id, Link.idempotency_key == idempotency_key)
        )
        return result.scalar_one_or_none()

    async def count_user_links(self, owner_id: int) -> int:
        res = await self.db.execute(select(func.count(Link.id)).where(Link.owner_id == owner_id))
        return int(res.scalar_one() or 0)

    async def insert_link(
        self,
        *,
        owner_id: int,
        short_code: str,
        original_url: str,
        expires_at: datetime | None,
        title: str | None = None,
        description: str | None = None,
        tags: str | None = None,
        password_hash: str | None = None,
        domain_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> Link:
        # INSERT ... RETURNING avoids the extra post-insert refresh SELECT round-trip (Postgres + SQLite 3.35+)
        stmt = (
            insert(Link)
            .values(
                owner_id=owner_id,
                short_code=short_code,
                original_url=original_url,
                expires_at=expires_at,
                title=title,
                description=description,
                tags=tags,
                password_hash=password_hash,
                domain_id=domain_id,
                idempotency_key=idempotency_key,
            )
            .returning(Link)
        )
        row = (await self.db.execute(stmt)).scalar_one()
        await self.db.commit()
        return row

    async def insert_links_bulk(self, rows: list[dict[str, Any]]) -> list[Link]:
        if not rows:
            return []
        created: list[Link] = []
        chunk_size = 500
        for i in range(0, len(rows), chunk_size):
            chunk = rows[i : i + chunk_size]
            stmt = insert(Link).values(chunk).returning(Link)
            created.extend((await self.db.execute(stmt)).scalars().all())
        await self.db.commit()
        return created

    def _apply_link_filters(
        self,
        stmt: Any,
        *,
        owner_id: int,
        q: str | None = None,
        is_active: bool | None = None,
        tag: str | None = None,
        expired: bool | None = None,
    ) -> Any:
        stmt = stmt.where(Link.owner_id == owner_id)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(Link.short_code.ilike(like), Link.original_url.ilike(like), Link.title.ilike(like))
            )
        if is_active is not None:
            stmt = stmt.where(Link.is_active.is_(is_active))
        if tag:
            stmt = stmt.where(Link.tags.ilike(f"%{tag.strip()}%"))
        if expired is not None:
            now = utc_now()
            if expired:
                stmt = stmt.where(Link.expires_at.is_not(None), Link.expires_at <= now)
            else:
                stmt = stmt.where(or_(Link.expires_at.is_(None), Link.expires_at > now))
        return stmt

    def _order_col(self, sort_by: str, sort_dir: str) -> tuple[Any, Any]:
        col = {"created_at": Link.created_at, "clicks": Link.clicks, "short_code": Link.short_code}.get(
            sort_by, Link.created_at
        )
        primary = col.asc() if sort_dir == "asc" else col.desc()
        tie = Link.id.asc() if sort_dir == "asc" else Link.id.desc()
        return primary, tie

    async def list_links(
        self,
        owner_id: int,
        skip: int = 0,
        limit: int = 20,
        *,
        include_total: bool = True,
        q: str | None = None,
        is_active: bool | None = None,
        tag: str | None = None,
        expired: bool | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
    ) -> tuple[int, list[Link]]:
        total = 0
        if include_total:
            cnt_stmt = self._apply_link_filters(
                select(func.count(Link.id)), owner_id=owner_id, q=q, is_active=is_active, tag=tag, expired=expired
            )
            total = int((await self.db.execute(cnt_stmt)).scalar_one() or 0)
        primary_ord, tie_ord = self._order_col(sort_by, sort_dir)
        item_stmt = self._apply_link_filters(
            select(Link), owner_id=owner_id, q=q, is_active=is_active, tag=tag, expired=expired
        )
        item_result = await self.db.execute(item_stmt.order_by(primary_ord, tie_ord).offset(skip).limit(limit))
        return total, list(item_result.scalars().all())

    async def list_links_keyset(
        self,
        owner_id: int,
        *,
        limit: int = 20,
        cursor_created_at: datetime | None = None,
        cursor_id: int | None = None,
        q: str | None = None,
        is_active: bool | None = None,
        tag: str | None = None,
        expired: bool | None = None,
    ) -> tuple[list[Link], bool]:
        """O(log N) keyset pagination avoiding deep OFFSET scans."""
        stmt = self._apply_link_filters(
            select(Link), owner_id=owner_id, q=q, is_active=is_active, tag=tag, expired=expired
        )
        if cursor_created_at is not None and cursor_id is not None:
            bind = self.db.get_bind()
            if bind.dialect.name == "sqlite":
                ts_utc = (
                    cursor_created_at.replace(tzinfo=None)
                    if cursor_created_at.tzinfo is None
                    else cursor_created_at
                )
                ts_str = ts_utc.strftime("%Y-%m-%d %H:%M:%S")
                stmt = stmt.where(
                    or_(
                        func.datetime(Link.created_at) < ts_str,
                        and_(func.datetime(Link.created_at) == ts_str, Link.id < cursor_id),
                    )
                )
            else:
                stmt = stmt.where(
                    or_(
                        Link.created_at < cursor_created_at,
                        and_(Link.created_at == cursor_created_at, Link.id < cursor_id),
                    )
                )
        stmt = stmt.order_by(Link.created_at.desc(), Link.id.desc()).limit(limit + 1)
        rows = list((await self.db.execute(stmt)).scalars().all())
        has_more = len(rows) > limit
        return (rows[:limit] if has_more else rows), has_more

    async def get_top_active_links(self, limit: int) -> list[Link]:
        now = utc_now()
        stmt = (
            select(Link)
            .where(
                Link.is_active.is_(True),
                or_(Link.expires_at.is_(None), Link.expires_at > now),
            )
            .order_by(Link.clicks.desc(), Link.id.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def update_link(
        self,
        link: Link,
        *,
        original_url: str | None = None,
        is_active: bool | None = None,
        expires_at: datetime | None = None,
        clear_expiration: bool = False,
        title: str | None = None,
        description: str | None = None,
        tags: str | None = None,
        password_hash: str | None = None,
        clear_password: bool = False,
        expected_version: int | None = None,
    ) -> Link | None:
        values: dict[str, Any] = {"version": link.version + 1}
        if original_url is not None:
            values["original_url"] = original_url
        if is_active is not None:
            values["is_active"] = is_active
        if clear_expiration:
            values["expires_at"] = None
        elif expires_at is not None:
            values["expires_at"] = expires_at
        if title is not None:
            values["title"] = title
        if description is not None:
            values["description"] = description
        if tags is not None:
            values["tags"] = tags
        if clear_password:
            values["password_hash"] = None
        elif password_hash is not None:
            values["password_hash"] = password_hash

        where_clauses = [Link.id == link.id]
        if expected_version is not None:
            where_clauses.append(Link.version == expected_version)
        res = await self.db.execute(update(Link).where(*where_clauses).values(**values).returning(Link))
        updated = res.scalar_one_or_none()
        if updated is None:
            await self.db.rollback()
            return None
        await self.db.commit()
        return updated

    async def delete_link(self, link: Link) -> None:
        await self.db.delete(link)
        await self.db.commit()

    async def delete_links_bulk(self, owner_id: int, short_codes: list[str]) -> list[str]:
        if not short_codes:
            return []
        res = await self.db.execute(
            delete(Link)
            .where(Link.owner_id == owner_id, Link.short_code.in_(short_codes))
            .returning(Link.short_code)
        )
        codes = [str(row[0]) for row in res.all()]
        await self.db.commit()
        return codes

    async def deactivate_link_by_code(self, short_code: str, *, flag_abuse: bool = False) -> bool:
        vals: dict[str, Any] = {"is_active": False}
        if flag_abuse:
            vals["flagged_abuse"] = True
        res = await self.db.execute(update(Link).where(Link.short_code == short_code).values(**vals))
        await self.db.commit()
        return bool(res.rowcount and res.rowcount > 0)

    # --- Analytics & rollups ---

    async def resolve_ids_by_codes(self, codes: set[str]) -> dict[str, int]:
        if not codes:
            return {}
        res = await self.db.execute(select(Link.short_code, Link.id).where(Link.short_code.in_(codes)))
        return {code: int(lid) for code, lid in res.all()}

    async def filter_existing_link_ids(self, link_ids: set[int]) -> set[int]:
        if not link_ids:
            return set()
        res = await self.db.execute(select(Link.id).where(Link.id.in_(link_ids)))
        return {int(row[0]) for row in res.all()}

    async def persist_click_batch(
        self,
        *,
        event_rows: list[dict[str, Any]],
        click_deltas: Counter[int],
    ) -> None:
        if event_rows:
            await self.db.execute(insert(ClickEvent.__table__), event_rows)
        if click_deltas:
            links_tbl = Link.__table__
            params = [{"b_id": lid, "b_delta": click_deltas[lid]} for lid in sorted(click_deltas)]
            await self.db.execute(
                links_tbl.update()
                .where(links_tbl.c.id == bindparam("b_id"))
                .values(clicks=links_tbl.c.clicks + bindparam("b_delta")),
                params,
            )
        await self.db.commit()

    async def get_overview_analytics(self, owner_id: int) -> dict[str, int]:
        now = utc_now()
        agg_stmt = select(
            func.count(Link.id).label("total_urls"),
            func.coalesce(func.sum(Link.clicks), 0).label("total_redirects"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Link.is_active.is_(True)) & ((Link.expires_at.is_(None)) | (Link.expires_at > now)),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("active_urls"),
            func.coalesce(
                func.sum(case(((Link.expires_at.is_not(None)) & (Link.expires_at <= now), 1), else_=0)),
                0,
            ).label("expired_urls"),
            func.coalesce(func.sum(case((Link.is_active.is_(False), 1), else_=0)), 0).label("inactive_urls"),
        ).where(Link.owner_id == owner_id)
        row = (await self.db.execute(agg_stmt)).one()

        cutoff_24h = now - timedelta(hours=24)
        cutoff_7d = now - timedelta(days=7)
        # Prefer pre-aggregated hourly click_rollups (O(hours)) over raw click_events scans
        rollup_stmt = (
            select(
                func.coalesce(
                    func.sum(case((ClickRollup.bucket_hour >= cutoff_24h, ClickRollup.clicks), else_=0)),
                    0,
                ).label("c24h"),
                func.coalesce(func.sum(ClickRollup.clicks), 0).label("c7d"),
            )
            .select_from(ClickRollup)
            .join(Link, ClickRollup.link_id == Link.id)
            .where(Link.owner_id == owner_id, ClickRollup.bucket_hour >= cutoff_7d)
        )
        click_row = (await self.db.execute(rollup_stmt)).one()
        return {
            "total_urls": int(row.total_urls or 0),
            "total_redirects": int(row.total_redirects or 0),
            "active_urls": int(row.active_urls or 0),
            "expired_urls": int(row.expired_urls or 0),
            "inactive_urls": int(row.inactive_urls or 0),
            "recent_clicks_24h": int(click_row.c24h or 0),
            "recent_clicks_7d": int(click_row.c7d or 0),
        }

    async def get_popular_links(self, owner_id: int, limit: int = 10) -> list[Link]:
        res = await self.db.execute(
            select(Link)
            .where(Link.owner_id == owner_id)
            .order_by(Link.clicks.desc(), Link.id.desc())
            .limit(limit)
        )
        return list(res.scalars().all())

    async def get_timeseries(
        self,
        owner_id: int,
        *,
        short_code: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        granularity: str = "hour",
    ) -> list[dict[str, Any]]:
        stmt = (
            select(
                ClickRollup.bucket_hour,
                func.sum(ClickRollup.clicks).label("clicks"),
                func.sum(ClickRollup.unique_visitors).label("uniq"),
            )
            .select_from(ClickRollup)
            .join(Link, ClickRollup.link_id == Link.id)
            .where(Link.owner_id == owner_id)
        )
        if short_code:
            stmt = stmt.where(Link.short_code == short_code)
        if start:
            stmt = stmt.where(ClickRollup.bucket_hour >= start)
        if end:
            stmt = stmt.where(ClickRollup.bucket_hour <= end)
        stmt = stmt.group_by(ClickRollup.bucket_hour).order_by(ClickRollup.bucket_hour.asc())
        rows = (await self.db.execute(stmt)).all()

        if granularity == "day":
            by_day: dict[str, list[int]] = {}
            for bkt, clicks, uniq in rows:
                day_key = bkt.strftime("%Y-%m-%d") if hasattr(bkt, "strftime") else str(bkt)[:10]
                acc = by_day.setdefault(day_key, [0, 0])
                acc[0] += int(clicks or 0)
                acc[1] += int(uniq or 0)
            return [{"bucket": k, "clicks": v[0], "unique_visitors": v[1]} for k, v in sorted(by_day.items())]

        return [
            {
                "bucket": bkt.isoformat() if hasattr(bkt, "isoformat") else str(bkt),
                "clicks": int(clicks or 0),
                "unique_visitors": int(uniq or 0),
            }
            for bkt, clicks, uniq in rows
        ]

    async def get_breakdown(
        self,
        owner_id: int,
        *,
        short_code: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        base_filters = [Link.owner_id == owner_id]
        if short_code:
            base_filters.append(Link.short_code == short_code)
        if start:
            base_filters.append(ClickEvent.occurred_at >= start)
        if end:
            base_filters.append(ClickEvent.occurred_at <= end)

        tot_row = (
            await self.db.execute(
                select(
                    func.count(ClickEvent.id),
                    func.count(func.distinct(ClickEvent.ip_hash)),
                )
                .select_from(ClickEvent)
                .join(Link, ClickEvent.link_id == Link.id)
                .where(*base_filters)
            )
        ).one()

        async def _top(col: Any) -> list[dict[str, Any]]:
            stmt = (
                select(func.coalesce(col, "unknown").label("v"), func.count(ClickEvent.id).label("cnt"))
                .select_from(ClickEvent)
                .join(Link, ClickEvent.link_id == Link.id)
                .where(*base_filters)
                .group_by("v")
                .order_by(func.count(ClickEvent.id).desc())
                .limit(limit)
            )
            return [{"value": str(v), "count": int(c)} for v, c in (await self.db.execute(stmt)).all()]

        return {
            "total_events": int(tot_row[0] or 0),
            "unique_visitors_approx": int(tot_row[1] or 0),
            "referrers": await _top(ClickEvent.referrer_domain),
            "browsers": await _top(ClickEvent.browser),
            "operating_systems": await _top(ClickEvent.os),
            "devices": await _top(ClickEvent.device_type),
            "countries": await _top(ClickEvent.country),
        }

    async def get_export_rows(self, owner_id: int, limit: int = 10_000) -> list[Link]:
        res = await self.db.execute(
            select(Link).where(Link.owner_id == owner_id).order_by(Link.clicks.desc(), Link.id.desc()).limit(limit)
        )
        return list(res.scalars().all())

    # --- Abuse, Blocklist, Audit, DLQ ---

    async def is_domain_blocked(self, host: str) -> bool:
        if not host:
            return False
        res = await self.db.execute(select(BlockedDomain.id).where(BlockedDomain.domain == host.lower()))
        return res.scalar_one_or_none() is not None

    async def find_blocked_domains(self, hosts: set[str]) -> set[str]:
        """Single batched lookup replacing N+1 blocklist checks during bulk link creation."""
        clean = {h.lower() for h in hosts if h}
        if not clean:
            return set()
        res = await self.db.execute(select(BlockedDomain.domain).where(BlockedDomain.domain.in_(clean)))
        return {str(row[0]).lower() for row in res.all()}

    async def add_blocked_domain(self, *, domain: str, reason: str, created_by: int | None) -> BlockedDomain:
        row = BlockedDomain(domain=domain.lower(), reason=reason, created_by=created_by)
        self.db.add(row)
        await self.db.commit()
        await self.db.refresh(row)
        return row

    async def list_blocked_domains(self) -> list[BlockedDomain]:
        return list((await self.db.execute(select(BlockedDomain).order_by(BlockedDomain.id.desc()))).scalars().all())

    async def delete_blocked_domain(self, domain: str) -> bool:
        res = await self.db.execute(delete(BlockedDomain).where(BlockedDomain.domain == domain.lower()))
        await self.db.commit()
        return bool(res.rowcount and res.rowcount > 0)

    async def create_abuse_report(
        self,
        *,
        link_id: int | None,
        short_code: str,
        reporter_ip_hash: str | None,
        reason: str,
    ) -> AbuseReport:
        rep = AbuseReport(
            link_id=link_id,
            short_code=short_code,
            reporter_ip_hash=reporter_ip_hash,
            reason=reason,
        )
        self.db.add(rep)
        await self.db.commit()
        await self.db.refresh(rep)
        return rep

    async def list_abuse_reports(self, status_filter: str | None = None, limit: int = 50) -> list[AbuseReport]:
        stmt = select(AbuseReport)
        if status_filter:
            stmt = stmt.where(AbuseReport.status == status_filter)
        return list((await self.db.execute(stmt.order_by(AbuseReport.id.desc()).limit(limit))).scalars().all())

    async def resolve_abuse_report(self, report_id: int, *, status: str, resolved_by: int) -> AbuseReport | None:
        rep = (await self.db.execute(select(AbuseReport).where(AbuseReport.id == report_id))).scalar_one_or_none()
        if rep is None:
            return None
        rep.status = status
        rep.resolved_by = resolved_by
        rep.resolved_at = utc_now()
        await self.db.commit()
        await self.db.refresh(rep)
        return rep

    async def write_audit_log(
        self,
        *,
        actor_user_id: int | None,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        metadata_json: str | None = None,
        request_id: str | None = None,
    ) -> None:
        self.db.add(
            AuditLog(
                actor_user_id=actor_user_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                metadata_json=metadata_json,
                request_id=request_id,
            )
        )
        await self.db.commit()

    async def list_audit_logs(self, limit: int = 100) -> list[AuditLog]:
        return list((await self.db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))).scalars().all())

    async def list_dlq(self, limit: int = 100) -> list[AnalyticsDeadLetter]:
        return list(
            (await self.db.execute(select(AnalyticsDeadLetter).order_by(AnalyticsDeadLetter.id.desc()).limit(limit)))
            .scalars()
            .all()
        )

    async def cleanup_expired_batch(
        self,
        *,
        batch_size: int,
        hard_delete: bool = False,
        now: datetime | None = None,
    ) -> list[str]:
        """Idempotently deactivate or remove one bounded batch of expired links."""
        cutoff = now or utc_now()
        if hard_delete:
            candidate_stmt = (
                select(Link.id, Link.short_code)
                .where(Link.expires_at.is_not(None), Link.expires_at <= cutoff)
                .limit(batch_size)
            )
        else:
            candidate_stmt = (
                select(Link.id, Link.short_code)
                .where(
                    Link.is_active.is_(True),
                    Link.expires_at.is_not(None),
                    Link.expires_at <= cutoff,
                )
                .limit(batch_size)
            )
        rows = (await self.db.execute(candidate_stmt)).all()
        if not rows:
            return []

        ids = [int(r[0]) for r in rows]
        codes = [str(r[1]) for r in rows]
        if hard_delete:
            await self.db.execute(delete(Link).where(Link.id.in_(ids)))
        else:
            await self.db.execute(update(Link).where(Link.id.in_(ids)).values(is_active=False))
        await self.db.commit()
        return codes
