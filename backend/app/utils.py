import secrets
import string
from datetime import datetime, timezone

# Unambiguous-enough base62 alphabet (kept simple on purpose; swap for a
# confusable-character-free set like Crockford's Base32 if needed later)
_ALPHABET = string.ascii_letters + string.digits


def generate_short_code(length: int = 7) -> str:
    """Cryptographically random short code. Collision odds at length 7 over
    62 chars are ~1 in 3.5 trillion, so the DB uniqueness check in crud.py is
    a cheap belt-and-suspenders retry rather than the primary defense."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def is_past(value: datetime | None) -> bool:
    return value is not None and as_utc(value) <= utc_now()
