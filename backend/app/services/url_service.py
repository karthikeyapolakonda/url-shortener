"""Business logic for URL management, quotas, idempotency, bulk ops,
password-protected links, startup cache prewarming, and ultra-fast redirection."""

from __future__ import annotations

import base64
import time
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from ..cache import (
    CachedLink,
    cache_link,
    cache_links_batch,
    get_cached_link,
    invalidate_link_cache,
    invalidate_link_caches,
    resolve_link_singleflight,
    to_cached_link,
)
from ..core.config import settings
from ..core.exceptions import (
    BlockedUrlError,
    ConflictError,
    DuplicateShortCodeError,
    QuotaExceededError,
    ResourceNotFoundError,
    ShortCodeGenerationError,
)
from ..core.security import hash_password_async, verify_password_async
from ..db.session import ReadAsyncSessionLocal, fetch_redirect_target_core
from ..models import Link, User
from ..monitoring.metrics import (
    LINK_CREATIONS_TOTAL,
    REDIRECT_EXPIRED_COUNTER,
    REDIRECT_NOT_FOUND_COUNTER,
    REDIRECT_OK_COUNTER,
)
from ..repositories.url_repository import URLRepository
from ..schemas import (
    LinkBulkCreate,
    LinkBulkCreateOut,
    LinkBulkDeleteOut,
    LinkCreate,
    LinkListOut,
    LinkOut,
    LinkUpdate,
)
from ..utils.privacy import extract_host
from ..utils.short_code import as_utc, generate_short_code, utc_now
from .analytics_service import ClickAnalyticsBuffer, analytics_buffer


def _encode_cursor(created_at: datetime, link_id: int) -> str:
    raw = f"{as_utc(created_at).isoformat()}|{link_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, int]:
    padded = cursor + "=" * (-len(cursor) % 4)
    decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    ts_str, id_str = decoded.rsplit("|", 1)
    return datetime.fromisoformat(ts_str), int(id_str)


def _build_link_out(link: Link, buffer: ClickAnalyticsBuffer) -> LinkOut:
    live_clicks = link.clicks + buffer.pending_clicks(link.short_code)
    return LinkOut(
        short_code=link.short_code,
        short_url=f"{settings.base_url.rstrip('/')}/{link.short_code}",
        original_url=link.original_url,
        created_at=link.created_at,
        expires_at=link.expires_at,
        clicks=live_clicks,
        is_active=link.is_active,
        title=link.title,
        description=link.description,
        tags=link.tags,
        has_password=bool(link.password_hash),
        domain_id=link.domain_id,
        version=link.version,
        flagged_abuse=bool(link.flagged_abuse),
    )


class URLService:
    def __init__(self, repo: URLRepository, buffer: ClickAnalyticsBuffer = analytics_buffer) -> None:
        self.repo = repo
        self.buffer = buffer

    async def _validate_domain_and_blocklist(self, url_str: str, domain_id: int | None, owner: User) -> None:
        host = extract_host(url_str)
        if await self.repo.is_domain_blocked(host):
            raise BlockedUrlError(f"Destination domain '{host}' is blocked")
        if domain_id is not None:
            dom = await self.repo.get_owned_custom_domain(owner.id, domain_id)
            if dom is None or not dom.is_verified or not dom.is_active:
                raise ResourceNotFoundError("Verified custom domain not found")

    async def create_link(
        self,
        payload: LinkCreate,
        owner: User,
        *,
        idempotency_key: str | None = None,
    ) -> LinkOut:
        url_str = str(payload.url)
        if idempotency_key:
            existing = await self.repo.get_link_by_idempotency_key(owner.id, idempotency_key)
            if existing is not None:
                return _build_link_out(existing, self.buffer)

        max_links = getattr(owner, "max_links", settings.default_user_max_links) or settings.default_user_max_links
        if await self.repo.count_user_links(owner.id) >= max_links:
            raise QuotaExceededError("Maximum link quota reached for this account")

        await self._validate_domain_and_blocklist(url_str, payload.domain_id, owner)

        pw_hash = await hash_password_async(payload.password) if payload.password else None
        expires_at = utc_now() + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None

        for attempt in range(settings.max_generation_retries):
            short_code = payload.custom_code or generate_short_code(settings.short_code_length)
            try:
                link = await self.repo.insert_link(
                    owner_id=owner.id,
                    short_code=short_code,
                    original_url=url_str,
                    expires_at=expires_at,
                    title=payload.title,
                    description=payload.description,
                    tags=payload.tags,
                    password_hash=pw_hash,
                    domain_id=payload.domain_id,
                    idempotency_key=idempotency_key,
                )
            except IntegrityError as exc:
                await self.repo.db.rollback()
                if idempotency_key:
                    existing = await self.repo.get_link_by_idempotency_key(owner.id, idempotency_key)
                    if existing is not None:
                        return _build_link_out(existing, self.buffer)
                if payload.custom_code:
                    raise DuplicateShortCodeError(f"Code '{payload.custom_code}' is already taken") from exc
                if attempt == settings.max_generation_retries - 1:
                    raise ShortCodeGenerationError("Could not generate a unique short code, please retry") from exc
                continue

            await cache_link(link)
            LINK_CREATIONS_TOTAL.labels("custom" if payload.custom_code else "random").inc()
            return _build_link_out(link, self.buffer)

        raise ShortCodeGenerationError("Could not generate a unique short code, please retry")

    async def bulk_create_links(self, payload: LinkBulkCreate, owner: User) -> LinkBulkCreateOut:
        """Create up to 100 short links in a single transaction with pipelined cache warming."""
        max_links = getattr(owner, "max_links", settings.default_user_max_links) or settings.default_user_max_links
        current_count = await self.repo.count_user_links(owner.id)
        if current_count + len(payload.items) > max_links:
            raise QuotaExceededError("Bulk request would exceed account link quota")

        now = utc_now()
        hosts = {extract_host(str(item.url)) for item in payload.items}
        if await self.repo.find_blocked_domains(hosts):
            raise BlockedUrlError("One or more destination domains are blocked")
        domain_ids = {item.domain_id for item in payload.items if item.domain_id is not None}
        if domain_ids:
            valid_domains = await self.repo.find_verified_owned_domain_ids(owner.id, domain_ids)
            if valid_domains != domain_ids:
                raise ResourceNotFoundError("Verified custom domain not found")
        seen_custom: set[str] = set()
        rows: list[dict[str, object]] = []
        for item in payload.items:
            url_str = str(item.url)
            if item.custom_code:
                if item.custom_code in seen_custom:
                    raise DuplicateShortCodeError(f"Duplicate custom code '{item.custom_code}' in batch")
                seen_custom.add(item.custom_code)
            code = item.custom_code or generate_short_code(settings.short_code_length)
            expires_at = now + timedelta(days=item.expires_in_days) if item.expires_in_days else None
            pw_hash = await hash_password_async(item.password) if item.password else None
            rows.append(
                {
                    "owner_id": owner.id,
                    "short_code": code,
                    "original_url": url_str,
                    "expires_at": expires_at,
                    "title": item.title,
                    "description": item.description,
                    "tags": item.tags,
                    "password_hash": pw_hash,
                    "domain_id": item.domain_id,
                }
            )

        try:
            links = await self.repo.insert_links_bulk(rows)
        except IntegrityError as exc:
            await self.repo.db.rollback()
            raise DuplicateShortCodeError("One or more short codes in the batch already exist") from exc

        await cache_links_batch(links)
        custom_count = sum(1 for item in payload.items if item.custom_code)
        random_count = len(payload.items) - custom_count
        if custom_count:
            LINK_CREATIONS_TOTAL.labels("custom").inc(custom_count)
        if random_count:
            LINK_CREATIONS_TOTAL.labels("random").inc(random_count)
        return LinkBulkCreateOut(created=len(links), items=[_build_link_out(link, self.buffer) for link in links])

    async def bulk_delete_links(self, owner_id: int, short_codes: list[str]) -> LinkBulkDeleteOut:
        deleted_codes = await self.repo.delete_links_bulk(owner_id, short_codes)
        if deleted_codes:
            await invalidate_link_caches(deleted_codes)
        return LinkBulkDeleteOut(deleted=len(deleted_codes), deleted_codes=deleted_codes)

    async def list_links(
        self,
        owner_id: int,
        skip: int = 0,
        limit: int = 20,
        *,
        cursor: str | None = None,
        include_total: bool = True,
        q: str | None = None,
        is_active: bool | None = None,
        tag: str | None = None,
        expired: bool | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
    ) -> LinkListOut:
        if cursor is not None:
            try:
                cursor_ts, cursor_id = _decode_cursor(cursor)
            except Exception as exc:
                raise ValueError("Invalid pagination cursor") from exc
            items, has_more = await self.repo.list_links_keyset(
                owner_id,
                limit=limit,
                cursor_created_at=cursor_ts,
                cursor_id=cursor_id,
                q=q,
                is_active=is_active,
                tag=tag,
                expired=expired,
            )
            next_cursor = _encode_cursor(items[-1].created_at, items[-1].id) if (has_more and items) else None
            return LinkListOut(
                total=0,
                items=[_build_link_out(item, self.buffer) for item in items],
                next_cursor=next_cursor,
                has_more=has_more,
            )

        total, items = await self.repo.list_links(
            owner_id,
            skip=skip,
            limit=limit,
            include_total=include_total,
            q=q,
            is_active=is_active,
            tag=tag,
            expired=expired,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
        has_more = (skip + len(items)) < total if include_total else (len(items) == limit)
        next_cursor = _encode_cursor(items[-1].created_at, items[-1].id) if (has_more and items) else None
        return LinkListOut(
            total=total,
            items=[_build_link_out(item, self.buffer) for item in items],
            next_cursor=next_cursor,
            has_more=has_more,
        )

    async def get_link_stats(self, owner_id: int, short_code: str) -> LinkOut:
        link = await self.repo.get_owned_link_by_code(owner_id, short_code)
        if link is None:
            raise ResourceNotFoundError("Short link not found")
        return _build_link_out(link, self.buffer)

    async def update_link(self, owner_id: int, short_code: str, payload: LinkUpdate) -> LinkOut:
        link = await self.repo.get_owned_link_by_code(owner_id, short_code)
        if link is None:
            raise ResourceNotFoundError("Short link not found")
        if payload.url is not None and await self.repo.is_domain_blocked(extract_host(str(payload.url))):
            raise BlockedUrlError("Destination domain is blocked")
        if payload.expected_version is not None and link.version != payload.expected_version:
            raise ConflictError("Link was modified concurrently; reload and retry")

        expires_at = utc_now() + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
        pw_hash = await hash_password_async(payload.password) if payload.password else None
        updated = await self.repo.update_link(
            link,
            original_url=str(payload.url) if payload.url is not None else None,
            is_active=payload.is_active,
            expires_at=expires_at,
            clear_expiration=payload.clear_expiration,
            title=payload.title,
            description=payload.description,
            tags=payload.tags,
            password_hash=pw_hash,
            clear_password=payload.clear_password,
            expected_version=payload.expected_version,
        )
        if updated is None:
            raise ConflictError("Link was modified concurrently; reload and retry")
        # Pure delete-on-write invalidation avoids concurrent update-vs-delete cache resurrection.
        await invalidate_link_cache(short_code)
        return _build_link_out(updated, self.buffer)

    async def delete_link(self, owner_id: int, short_code: str) -> None:
        link = await self.repo.get_owned_link_by_code(owner_id, short_code)
        if link is None:
            raise ResourceNotFoundError("Short link not found")
        await self.repo.delete_link(link)
        await invalidate_link_cache(short_code)

    async def verify_link_password_status(self, short_code: str, password: str) -> tuple[str, str | None]:
        """Return (status, original_url) where status in {'ok', 'expired', 'invalid'}."""
        link = await self.repo.get_link_by_code(short_code)
        if link is None or not link.is_active:
            return "invalid", None
        if link.expires_at is not None and as_utc(link.expires_at) <= utc_now():
            return "expired", None
        if not link.password_hash:
            return "ok", link.original_url
        ok = await verify_password_async(password, link.password_hash)
        return ("ok", link.original_url) if ok else ("invalid", None)

    async def verify_link_password(self, short_code: str, password: str) -> tuple[bool, str | None]:
        status_name, target_url = await self.verify_link_password_status(short_code, password)
        return (status_name == "ok", target_url)


async def prewarm_top_links(limit: int | None = None) -> int:
    """Warm the hottest active links into L1+L2 on startup to avoid cold-start storms."""
    target = settings.cache_prewarm_limit if limit is None else limit
    if target <= 0 or not settings.cache_enabled:
        return 0
    try:
        async with ReadAsyncSessionLocal() as db:
            links = await URLRepository(db).get_top_active_links(target)
        await cache_links_batch(links)
        return len(links)
    except Exception:
        return 0


async def _load_redirect_target_from_db(short_code: str) -> CachedLink | None:
    """Uses compiled Core SELECT on read_engine (bypasses ORM AsyncSession overhead)."""
    row = await fetch_redirect_target_core(short_code)
    if row is None:
        return None
    link_id, code, original_url, is_active, expires_at, has_password = row
    return to_cached_link(
        link_id=link_id,
        short_code=code,
        original_url=original_url,
        is_active=is_active,
        expires_at=expires_at,
        has_password=has_password,
    )


async def resolve_redirect(
    short_code: str,
    *,
    ip_address: str | None,
    user_agent: str | None,
    referer: str | None,
    country: str | None = None,
) -> tuple[str, str | None]:
    """Resolve short_code using L1 -> L2 -> singleflight Core read-replica DB fallback."""
    found, entry = await get_cached_link(short_code)
    if not found:
        entry = await resolve_link_singleflight(short_code, lambda: _load_redirect_target_from_db(short_code))

    if entry is None or not entry.is_active:
        REDIRECT_NOT_FOUND_COUNTER.inc()
        return "not_found", None

    if entry.expires_at_ts is not None and entry.expires_at_ts <= time.time():
        REDIRECT_EXPIRED_COUNTER.inc()
        return "expired", None

    if entry.has_password:
        return "password_required", None

    if analytics_buffer.backend == "memory":
        analytics_buffer.enqueue(
            link_id=entry.link_id,
            short_code=short_code,
            ip_address=ip_address,
            user_agent=user_agent,
            referer=referer,
            country=country,
        )
    else:
        await analytics_buffer.ingest_event(
            link_id=entry.link_id,
            short_code=short_code,
            ip_address=ip_address,
            user_agent=user_agent,
            referer=referer,
            country=country,
        )
    REDIRECT_OK_COUNTER.inc()
    return "ok", entry.original_url
