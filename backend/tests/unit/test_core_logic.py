from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.exceptions import DuplicateShortCodeError, ShortCodeGenerationError
from app.schemas import LinkCreate, LinkUpdate
from app.services.url_service import URLService
from app.utils.privacy import detect_suspicious_url, extract_referrer_domain, hash_ip, parse_user_agent
from app.utils.short_code import BASE62_ALPHABET, as_utc, generate_short_code, is_past


def test_short_code_generation_base62_and_length():
    codes = {generate_short_code(7) for _ in range(200)}
    assert len(codes) == 200
    for code in codes:
        assert len(code) == 7
        assert set(code).issubset(set(BASE62_ALPHABET))
    assert len(generate_short_code(12)) == 12
    with pytest.raises(ValueError):
        generate_short_code(0)


def test_url_validation_rules():
    ok = LinkCreate(url="https://example.com/path?a=1")
    assert str(ok.url).startswith("https://example.com/")

    # Disallowed schemes
    with pytest.raises(ValidationError):
        LinkCreate(url="javascript:alert(1)")
    with pytest.raises(ValidationError):
        LinkCreate(url="ftp://example.com/file")

    # Max length enforcement (DB column is 2048)
    too_long = "https://example.com/" + ("a" * 2050)
    with pytest.raises(ValidationError):
        LinkCreate(url=too_long)

    # Reserved code & invalid alias characters
    for bad in ("api", "health", "metrics", "admin", "bad code!", "ab"):
        with pytest.raises(ValidationError):
            LinkCreate(url="https://example.com", custom_code=bad)

    # Empty or conflicting updates
    with pytest.raises(ValidationError):
        LinkUpdate()
    with pytest.raises(ValidationError):
        LinkUpdate(expires_in_days=5, clear_expiration=True)
    with pytest.raises(ValidationError):
        LinkUpdate(password="abcd", clear_password=True)


def test_expiration_helpers():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    assert is_past(None, now=now) is False
    assert is_past(now - timedelta(seconds=1), now=now) is True
    assert is_past(now, now=now) is True
    assert is_past(now + timedelta(seconds=1), now=now) is False
    naive = datetime(2026, 12, 21, 11, 59)
    assert as_utc(naive).tzinfo is UTC
    assert is_past(naive, now=now) is True


def test_production_secret_guard():
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            jwt_secret_key="change-this-secret-in-production",
            analytics_ip_hash_salt="custom-salt-123456",
            expose_dev_tokens=False,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            jwt_secret_key="too-short",
            analytics_ip_hash_salt="custom-salt-123456",
            expose_dev_tokens=False,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            jwt_secret_key="x" * 40,
            analytics_ip_hash_salt="change-this-analytics-salt-in-production",
            expose_dev_tokens=False,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            jwt_secret_key="x" * 40,
            analytics_ip_hash_salt="custom-salt-123456",
            expose_dev_tokens=True,
        )
    ok = Settings(
        environment="production",
        jwt_secret_key="x" * 40,
        analytics_ip_hash_salt="custom-salt-123456",
        expose_dev_tokens=False,
    )
    assert ok.environment == "production"


def test_privacy_helpers_and_suspicious_urls():
    assert hash_ip(None) is None
    assert hash_ip("unknown") is None
    h1 = hash_ip("10.0.0.1")
    assert h1 and len(h1) == 32 and h1 != "10.0.0.1"
    assert extract_referrer_domain("https://Example.COM/foo/bar") == "example.com"
    assert extract_referrer_domain(None) is None
    assert parse_user_agent(None) == ("unknown", "unknown", "unknown")
    assert parse_user_agent("Mozilla/5.0 (Windows NT 10.0) Edg/120.0")[0] == "edge"
    assert parse_user_agent("Mozilla/5.0 (Android 13; Mobile) Firefox/120.0") == ("firefox", "android", "mobile")
    assert parse_user_agent("Mozilla/5.0 (iPad; CPU OS 16_0) Safari/605.1") == ("safari", "ios", "tablet")
    assert parse_user_agent("Mozilla/5.0 (Macintosh; Intel Mac OS X) OPR/90.0") == ("opera", "macos", "desktop")
    assert parse_user_agent("curl/8.4.0 Linux") == ("bot", "linux", "bot")
    assert detect_suspicious_url("https://bank.com@evil.example/x") is not None
    assert detect_suspicious_url("https://example.com/%00") is not None
    assert detect_suspicious_url("http://metadata.google.internal/x") is not None
    assert detect_suspicious_url("https://example.com/ok") is None


async def test_url_service_collision_retry_and_exhaustion():
    repo = MagicMock()
    repo.db = MagicMock()
    repo.db.rollback = AsyncMock()
    repo.count_user_links = AsyncMock(return_value=0)
    repo.is_domain_blocked = AsyncMock(return_value=False)
    fake_link = MagicMock(
        id=1,
        short_code="uniq123",
        original_url="https://example.com",
        created_at=datetime.now(UTC),
        expires_at=None,
        clicks=0,
        is_active=True,
        title=None,
        description=None,
        tags=None,
        password_hash=None,
        domain_id=None,
        version=1,
        flagged_abuse=False,
    )
    err = IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
    repo.insert_link = AsyncMock(side_effect=[err, fake_link])
    owner = MagicMock(id=42, max_links=100)

    svc = URLService(repo)
    out = await svc.create_link(LinkCreate(url="https://example.com"), owner)
    assert out.short_code == "uniq123"
    assert repo.insert_link.call_count == 2
    assert repo.db.rollback.call_count == 1

    # Custom code duplicate fails fast without retrying
    repo.insert_link = AsyncMock(side_effect=err)
    with pytest.raises(DuplicateShortCodeError):
        await svc.create_link(LinkCreate(url="https://example.com", custom_code="taken1"), owner)
    assert repo.insert_link.call_count == 1

    # Random code exhaustion raises ShortCodeGenerationError
    repo.insert_link = AsyncMock(side_effect=err)
    with pytest.raises(ShortCodeGenerationError):
        await svc.create_link(LinkCreate(url="https://example.com"), owner)
