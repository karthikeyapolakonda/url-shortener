import secrets
import string
from datetime import UTC, datetime

# Full Base62 alphabet (case-sensitive): 62^7 = ~3.52 trillion possible codes
BASE62_ALPHABET = string.ascii_letters + string.digits


def generate_short_code(length: int = 7) -> str:
    """Generate a cryptographically random Base62 short code."""
    if length < 1:
        raise ValueError("short code length must be positive")
    return "".join(secrets.choice(BASE62_ALPHABET) for _ in range(length))


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def is_past(value: datetime | None, *, now: datetime | None = None) -> bool:
    if value is None:
        return False
    reference = now if now is not None else utc_now()
    return as_utc(value) <= as_utc(reference)
