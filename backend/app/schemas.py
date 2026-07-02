import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import AnyHttpUrl, BaseModel, EmailStr, Field, field_validator

# Codes that would collide with real API routes if allowed as a custom alias
RESERVED_CODES = {"api", "docs", "redoc", "openapi.json", "health", "favicon.ico", "static"}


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
    created_at: datetime

    model_config = {"from_attributes": True}


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class LinkCreate(BaseModel):
    url: AnyHttpUrl
    custom_code: str | None = Field(default=None, min_length=3, max_length=32)
    expires_in_days: int | None = Field(default=None, gt=0, le=3650)

    @field_validator("custom_code")
    @classmethod
    def validate_custom_code(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", v):
            raise ValueError("custom_code may only contain letters, numbers, hyphens and underscores")
        if v.lower() in RESERVED_CODES:
            raise ValueError(f"'{v}' is reserved and can't be used as a custom code")
        return v


class LinkOut(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    created_at: datetime
    expires_at: Optional[datetime] = None
    clicks: int
    is_active: bool

    model_config = {"from_attributes": True}


class LinkListOut(BaseModel):
    total: int
    items: list[LinkOut]


class HealthCheck(BaseModel):
    status: Literal["ok", "degraded"]
    checks: dict[str, str]
