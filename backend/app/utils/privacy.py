"""Privacy-preserving analytics enrichment, CSV safety, and suspicious-URL checks.

Never fetches or crawls destination URLs. Avoids storing raw client IP addresses in
new click records by hashing with a configurable salt.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from urllib.parse import urlparse

from ..core.config import settings

_BOT_RE = re.compile(r"(bot|crawl|spider|slurp|curl|wget|httpx|python-requests|monitor|uptime)", re.I)
_TABLET_RE = re.compile(r"(ipad|tablet|kindle|playbook|silk)", re.I)
_MOBILE_RE = re.compile(r"(mobile|iphone|ipod|android|windows phone)", re.I)
_SUSPICIOUS_PATTERNS = (
    re.compile(r"^https?://[^/]*@", re.I),  # userinfo@host phishing trick
    re.compile(r"^https?://[^/]*\\", re.I),  # backslash authority open-redirect trick
    re.compile(r"(javascript:|data:|vbscript:|file:)", re.I),
    re.compile(r"%00|\\x00", re.I),
)


@lru_cache(maxsize=8192)
def _hash_ip_cached(salt: str, ip_clean: str) -> str:
    return hashlib.sha256(f"{salt}:{ip_clean}".encode()).hexdigest()[:32]


def hash_ip(ip_address: str | None) -> str | None:
    if not ip_address or ip_address == "unknown":
        return None
    return _hash_ip_cached(settings.analytics_ip_hash_salt, ip_address.strip())


@lru_cache(maxsize=4096)
def _extract_referrer_domain_cached(referer: str) -> str | None:
    try:
        host = urlparse(referer).hostname
    except ValueError:
        return None
    if not host:
        return None
    return host.lower()[:255]


def extract_referrer_domain(referer: str | None) -> str | None:
    if not referer:
        return None
    return _extract_referrer_domain_cached(referer[:1024])


@lru_cache(maxsize=4096)
def _parse_user_agent_cached(ua: str) -> tuple[str, str, str]:
    ua_l = ua.lower()
    is_bot = bool(_BOT_RE.search(ua))

    if "edg/" in ua_l or "edge/" in ua_l:
        browser = "edge"
    elif "opr/" in ua_l or "opera" in ua_l:
        browser = "opera"
    elif "chrome/" in ua_l or "crios/" in ua_l:
        browser = "chrome"
    elif "firefox/" in ua_l or "fxios/" in ua_l:
        browser = "firefox"
    elif "safari/" in ua_l:
        browser = "safari"
    elif is_bot:
        browser = "bot"
    else:
        browser = "other"

    if "windows" in ua_l:
        os_name = "windows"
    elif "android" in ua_l:
        os_name = "android"
    elif "iphone" in ua_l or "ipad" in ua_l or "ios" in ua_l:
        os_name = "ios"
    elif "mac os x" in ua_l or "macintosh" in ua_l:
        os_name = "macos"
    elif "linux" in ua_l:
        os_name = "linux"
    else:
        os_name = "other"

    if is_bot:
        device = "bot"
    elif _TABLET_RE.search(ua):
        device = "tablet"
    elif _MOBILE_RE.search(ua):
        device = "mobile"
    else:
        device = "desktop"

    return browser, os_name, device


def parse_user_agent(user_agent: str | None) -> tuple[str, str, str]:
    """Return low-cost cached (browser, os, device_type) without heavy external UA databases."""
    if not user_agent:
        return "unknown", "unknown", "unknown"
    return _parse_user_agent_cached(user_agent[:512])


def sanitize_csv_cell(value: object) -> str:
    """Prevent spreadsheet formula injection in exported CSV files."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def detect_suspicious_url(url_str: str) -> str | None:
    """Return a reason string if a submitted destination URL looks deceptive/unsafe."""
    for pat in _SUSPICIOUS_PATTERNS:
        if pat.search(url_str):
            return "Destination URL contains a disallowed or deceptive pattern"
    try:
        parsed = urlparse(url_str)
    except ValueError:
        return "Malformed URL"
    if parsed.scheme.lower() not in {"http", "https"}:
        return "Only http and https URLs are allowed"
    if parsed.username or parsed.password:
        return "Credentials embedded in destination URLs are not allowed"
    host = (parsed.hostname or "").lower()
    if host in {"metadata.google.internal", "metadata.azure.com", "169.254.169.254", "169.254.170.2", "fd00:ec2::254"}:
        return "Destination host is blocked"
    if host.startswith("xn--") and len(host) > 40:
        return "Suspicious punycode destination host"
    return None


@lru_cache(maxsize=4096)
def extract_host(url_str: str) -> str:
    try:
        return (urlparse(url_str).hostname or "").lower()
    except ValueError:
        return ""
