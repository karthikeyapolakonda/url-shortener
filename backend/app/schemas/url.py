import re
from datetime import datetime
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, EmailStr, Field, field_validator, model_validator

from ..core.config import settings
from ..utils.privacy import detect_suspicious_url

# Codes that would collide with real API/ops routes if allowed as a custom alias
RESERVED_CODES = {
    "api",
    "docs",
    "redoc",
    "openapi.json",
    "health",
    "metrics",
    "favicon.ico",
    "static",
    "admin",
    "login",
    "logout",
    "register",
}
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_SHORT_CODE_RE = re.compile(r"[a-zA-Z0-9_-]+")
_DOMAIN_RE = re.compile(r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _validate_http_url(value: AnyHttpUrl) -> AnyHttpUrl:
    url_str = str(value)
    if len(url_str) > settings.max_url_length:
        raise ValueError(f"URL exceeds maximum allowed length of {settings.max_url_length} characters")
    if value.scheme not in {"http", "https"}:
        raise ValueError("Only http and https URLs are supported")
    if not value.host:
        raise ValueError("URL must include a valid host")
    if _CONTROL_CHAR_RE.search(url_str):
        raise ValueError("URL must not contain control characters")
    suspicious = detect_suspicious_url(url_str)
    if suspicious is not None:
        raise ValueError(suspicious)
    return value


def _validate_code(value: str | None) -> str | None:
    if value is None:
        return None
    if not _SHORT_CODE_RE.fullmatch(value):
        raise ValueError("custom_code may only contain letters, numbers, hyphens and underscores")
    if value.lower() in RESERVED_CODES:
        raise ValueError(f"'{value}' is reserved and can't be used as a custom code")
    return value


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: int
    email: EmailStr
    is_active: bool
    role: str = "user"
    is_verified: bool = False
    max_links: int = 10_000
    api_quota_per_minute: int = 120
    created_at: datetime

    model_config = {"from_attributes": True}


class Token(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=2048)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=2048)


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class EmailVerifyConfirm(BaseModel):
    token: str = Field(min_length=16, max_length=256)


class APIKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(default_factory=lambda: ["links:read", "links:write", "analytics:read"])
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10_000)
    expires_in_days: int | None = Field(default=None, gt=0, le=365)


class APIKeyOut(BaseModel):
    id: int
    name: str
    key_prefix: str
    scopes: str
    rate_limit_per_minute: int
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class APIKeyCreatedOut(APIKeyOut):
    api_key: str


class CustomDomainCreate(BaseModel):
    domain: str = Field(min_length=3, max_length=253)

    @field_validator("domain")
    @classmethod
    def validate_domain(cls, v: str) -> str:
        norm = v.strip().lower().rstrip(".")
        if not _DOMAIN_RE.fullmatch(norm):
            raise ValueError("Invalid domain name")
        return norm


class CustomDomainOut(BaseModel):
    id: int
    domain: str
    verification_token: str
    is_verified: bool
    verified_at: datetime | None = None
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class LinkCreate(BaseModel):
    url: AnyHttpUrl
    custom_code: str | None = Field(default=None, min_length=3, max_length=32)
    expires_in_days: int | None = Field(default=None, gt=0, le=3650)
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    tags: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=4, max_length=128)
    domain_id: int | None = Field(default=None, gt=0)

    @field_validator("url")
    @classmethod
    def validate_url(cls, v: AnyHttpUrl) -> AnyHttpUrl:
        return _validate_http_url(v)

    @field_validator("custom_code")
    @classmethod
    def validate_custom_code(cls, v: str | None) -> str | None:
        return _validate_code(v)


class LinkUpdate(BaseModel):
    url: AnyHttpUrl | None = None
    is_active: bool | None = None
    expires_in_days: int | None = Field(default=None, gt=0, le=3650)
    clear_expiration: bool = False
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    tags: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=4, max_length=128)
    clear_password: bool = False
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("url")
    @classmethod
    def validate_url(cls, v: AnyHttpUrl | None) -> AnyHttpUrl | None:
        return _validate_http_url(v) if v is not None else None

    @model_validator(mode="after")
    def validate_update(self) -> "LinkUpdate":
        if self.expires_in_days is not None and self.clear_expiration:
            raise ValueError("Cannot set both expires_in_days and clear_expiration")
        if self.password is not None and self.clear_password:
            raise ValueError("Cannot set both password and clear_password")
        if (
            self.url is None
            and self.is_active is None
            and self.expires_in_days is None
            and not self.clear_expiration
            and self.title is None
            and self.description is None
            and self.tags is None
            and self.password is None
            and not self.clear_password
        ):
            raise ValueError("At least one field must be provided for update")
        return self


class LinkOut(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    created_at: datetime
    expires_at: datetime | None = None
    clicks: int
    is_active: bool
    title: str | None = None
    description: str | None = None
    tags: str | None = None
    has_password: bool = False
    domain_id: int | None = None
    version: int = 1
    flagged_abuse: bool = False

    model_config = {"from_attributes": True}


class LinkListOut(BaseModel):
    total: int
    items: list[LinkOut]
    next_cursor: str | None = None
    has_more: bool = False


class LinkBulkCreate(BaseModel):
    items: list[LinkCreate] = Field(min_length=1, max_length=100)


class LinkBulkCreateOut(BaseModel):
    created: int
    items: list[LinkOut]


class LinkBulkDelete(BaseModel):
    short_codes: list[str] = Field(min_length=1, max_length=100)


class LinkBulkDeleteOut(BaseModel):
    deleted: int
    deleted_codes: list[str]


class PopularLinkOut(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    clicks: int
    created_at: datetime
    expires_at: datetime | None = None
    is_active: bool


class AnalyticsSummaryOut(BaseModel):
    total_urls: int
    active_urls: int
    expired_urls: int
    inactive_urls: int
    total_redirects: int
    recent_clicks_24h: int
    recent_clicks_7d: int
    top_links: list[PopularLinkOut]


class TimeSeriesPoint(BaseModel):
    bucket: str
    clicks: int
    unique_visitors: int


class BreakdownItem(BaseModel):
    value: str
    count: int


class AnalyticsBreakdownOut(BaseModel):
    total_events: int
    unique_visitors_approx: int
    referrers: list[BreakdownItem]
    browsers: list[BreakdownItem]
    operating_systems: list[BreakdownItem]
    devices: list[BreakdownItem]
    countries: list[BreakdownItem]


class AbuseReportCreate(BaseModel):
    short_code: str = Field(min_length=1, max_length=32)
    reason: str = Field(min_length=5, max_length=500)


class AbuseReportOut(BaseModel):
    id: int
    short_code: str
    reason: str
    status: str
    created_at: datetime
    resolved_at: datetime | None = None

    model_config = {"from_attributes": True}


class AbuseReportResolve(BaseModel):
    status: Literal["dismissed", "actioned"]
    deactivate_link: bool = False


class BlockedDomainCreate(BaseModel):
    domain: str = Field(min_length=3, max_length=253)
    reason: str = Field(min_length=3, max_length=255)

    @field_validator("domain")
    @classmethod
    def norm_domain(cls, v: str) -> str:
        return v.strip().lower().rstrip(".")


class BlockedDomainOut(BaseModel):
    id: int
    domain: str
    reason: str
    created_at: datetime

    model_config = {"from_attributes": True}


class AuditLogOut(BaseModel):
    id: int
    actor_user_id: int | None
    action: str
    resource_type: str
    resource_id: str | None
    metadata_json: str | None
    request_id: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class HealthCheck(BaseModel):
    status: Literal["ok", "degraded"]
    checks: dict[str, str]
