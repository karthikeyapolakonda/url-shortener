"""Test-data fixture loading, Zipf distribution, and bounded test-owned cleanup registry."""

from __future__ import annotations

import bisect
import json
import random
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import LoadTestConfig


def build_zipf_cdf(n: int, alpha: float = 1.15) -> list[float]:
    if n <= 0:
        return []
    weights = [1.0 / ((i + 1) ** alpha) for i in range(n)]
    total = sum(weights)
    cdf: list[float] = []
    acc = 0.0
    for w in weights:
        acc += w / total
        cdf.append(acc)
    cdf[-1] = 1.0
    return cdf


@dataclass
class TestFixtures:
    hot_codes: list[str] = field(default_factory=list)
    less_frequent_codes: list[str] = field(default_factory=list)
    expired_codes: list[str] = field(default_factory=list)
    zipf_cdf: list[float] = field(default_factory=list)
    expected_location_prefix: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _created_codes: list[str] = field(default_factory=list)
    _created_count: int = 0

    def has_redirect_codes(self) -> bool:
        return bool(self.hot_codes or self.less_frequent_codes)

    def pick_redirect_code(self, hot_probability: float = 0.80) -> str | None:
        if not self.hot_codes and not self.less_frequent_codes:
            return None
        if self.hot_codes and (not self.less_frequent_codes or random.random() < hot_probability):
            if self.zipf_cdf and len(self.zipf_cdf) == len(self.hot_codes):
                idx = bisect.bisect_left(self.zipf_cdf, random.random())
                return self.hot_codes[min(idx, len(self.hot_codes) - 1)]
            return random.choice(self.hot_codes)
        return random.choice(self.less_frequent_codes)

    def pick_expired_code(self) -> str | None:
        return random.choice(self.expired_codes) if self.expired_codes else None

    def pick_owned_created_code(self) -> str | None:
        with self._lock:
            return random.choice(self._created_codes) if self._created_codes else None

    def try_reserve_create_slot(self, max_allowed: int, count: int = 1) -> bool:
        """Reserve bounded write quota so virtual users never flood the DB with unlimited rows."""
        if max_allowed <= 0 or count <= 0:
            return False
        with self._lock:
            if self._created_count + count > max_allowed:
                return False
            self._created_count += count
            return True

    def release_create_slot(self, count: int = 1) -> None:
        with self._lock:
            self._created_count = max(0, self._created_count - count)

    def record_created_codes(self, codes: list[str]) -> None:
        with self._lock:
            for code in codes:
                if code and code not in self._created_codes:
                    self._created_codes.append(code)

    def snapshot_created_codes(self) -> list[str]:
        with self._lock:
            return list(self._created_codes)

    def remove_created_codes(self, codes: list[str]) -> None:
        drop = set(codes)
        with self._lock:
            self._created_codes = [c for c in self._created_codes if c not in drop]


def load_fixtures(cfg: LoadTestConfig) -> TestFixtures:
    hot: list[str] = list(cfg.hot_short_codes)
    less_freq: list[str] = list(cfg.cold_sample_codes)
    expired: list[str] = []
    expected_prefix = cfg.expected_location_prefix

    if cfg.short_codes_file:
        path = Path(cfg.short_codes_file)
        if not path.exists():
            raise FileNotFoundError(f"SHORT_CODES_FILE not found: {path}")
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw.get("hot_codes"), list):
            hot.extend(str(c).strip() for c in raw["hot_codes"] if str(c).strip())
        elif isinstance(raw.get("codes"), list):
            hot.extend(str(c).strip() for c in raw["codes"] if str(c).strip())
        if isinstance(raw.get("less_frequent_codes"), list):
            less_freq.extend(str(c).strip() for c in raw["less_frequent_codes"] if str(c).strip())
        elif isinstance(raw.get("cold_codes"), list):
            less_freq.extend(str(c).strip() for c in raw["cold_codes"] if str(c).strip())
        if isinstance(raw.get("expired_codes"), list):
            expired.extend(str(c).strip() for c in raw["expired_codes"] if str(c).strip())
        if not expected_prefix and isinstance(raw.get("expected_location_prefix"), str):
            expected_prefix = raw["expected_location_prefix"].strip()

    # Deduplicate preserving order
    hot = list(dict.fromkeys(hot))
    less_freq = list(dict.fromkeys(less_freq))
    expired = list(dict.fromkeys(expired))
    return TestFixtures(
        hot_codes=hot,
        less_frequent_codes=less_freq,
        expired_codes=expired,
        zipf_cdf=build_zipf_cdf(len(hot)),
        expected_location_prefix=expected_prefix,
    )


def cleanup_test_owned_links(
    *,
    host: str,
    bearer_token: str,
    codes: list[str],
    timeout_seconds: float = 10.0,
) -> dict[str, int]:
    """Delete ONLY links explicitly created and recorded during this load-test run.

    Uses `DELETE /api/links/bulk` in chunks of 100 (API limit). Never deletes arbitrary
    links, never flushes Redis, never truncates tables.
    """
    if not codes or not bearer_token:
        return {"requested": len(codes), "deleted": 0, "failed_batches": 0}
    import httpx

    deleted = 0
    failed_batches = 0
    hdrs = {"Authorization": f"Bearer {bearer_token}"}
    with httpx.Client(base_url=host, timeout=timeout_seconds) as client:
        for i in range(0, len(codes), 100):
            chunk = codes[i : i + 100]
            try:
                resp = client.request("DELETE", "/api/links/bulk", json={"short_codes": chunk}, headers=hdrs)
                if resp.status_code == 200:
                    deleted += int(resp.json().get("deleted", 0))
                else:
                    failed_batches += 1
            except Exception:
                failed_batches += 1
    return {"requested": len(codes), "deleted": deleted, "failed_batches": failed_batches}
