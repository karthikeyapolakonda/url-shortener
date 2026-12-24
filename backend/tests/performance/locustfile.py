"""Locust performance test suite for Stub URL Shortener.

Supports seeded code lists via env vars:
  SHORT_CODES_FILE: path to JSON file containing {"codes": [...], "tokens": [...]}
  MODE: "redirect_zipf" (default) | "redirect_random" | "create" | "mixed"
"""

from __future__ import annotations

import bisect
import json
import os
import random
from pathlib import Path

from locust import HttpUser, between, events, task

_CODES: list[str] = []
_TOKENS: list[str] = []
_CDF: list[float] = []
_MODE = os.environ.get("LOCUST_MODE", "redirect_zipf")


def _build_zipf_cdf(n: int, alpha: float = 1.15) -> list[float]:
    weights = [1.0 / ((i + 1) ** alpha) for i in range(n)]
    total = sum(weights)
    cdf: list[float] = []
    acc = 0.0
    for w in weights:
        acc += w / total
        cdf.append(acc)
    cdf[-1] = 1.0
    return cdf


@events.init.add_listener
def _load_seed_data(environment, **_kwargs) -> None:
    global _CODES, _TOKENS, _CDF
    seed_file = os.environ.get("SHORT_CODES_FILE", "")
    if seed_file and Path(seed_file).exists():
        data = json.loads(Path(seed_file).read_text(encoding="utf-8"))
        _CODES = data.get("codes", [])
        _TOKENS = data.get("tokens", [])
        if _CODES:
            _CDF = _build_zipf_cdf(len(_CODES), alpha=1.15)


class UrlShortenerUser(HttpUser):
    wait_time = between(0.0, 0.0)
    _seq = 0

    def _pick_zipf(self) -> str:
        idx = bisect.bisect_left(_CDF, random.random())
        return _CODES[idx if idx < len(_CODES) else len(_CODES) - 1]

    @task
    def execute_workload(self) -> None:
        if not _CODES:
            self.client.get("/health/live", name="health_live")
            return

        if _MODE == "redirect_zipf":
            code = self._pick_zipf()
            with self.client.get(
                f"/{code}",
                name="GET /{short_code} (zipf)",
                allow_redirects=False,
                catch_response=True,
            ) as r:
                if r.status_code == 307:
                    r.success()
                else:
                    r.failure(f"unexpected {r.status_code}")
        elif _MODE == "redirect_random":
            code = _CODES[random.randrange(len(_CODES))]
            with self.client.get(
                f"/{code}",
                name="GET /{short_code} (random)",
                allow_redirects=False,
                catch_response=True,
            ) as r:
                if r.status_code == 307:
                    r.success()
                else:
                    r.failure(f"unexpected {r.status_code}")
        elif _MODE == "create":
            self._seq += 1
            token = _TOKENS[self._seq % len(_TOKENS)]
            with self.client.post(
                "/api/links",
                json={"url": f"https://example.com/locust/{random.getrandbits(32)}/{self._seq}"},
                headers={"Authorization": f"Bearer {token}"},
                name="POST /api/links",
                catch_response=True,
            ) as r:
                if r.status_code == 201:
                    r.success()
                else:
                    r.failure(f"unexpected {r.status_code}")
        else:
            roll = random.random()
            if roll < 0.85:
                code = self._pick_zipf()
                with self.client.get(
                    f"/{code}",
                    name="GET /{short_code}",
                    allow_redirects=False,
                    catch_response=True,
                ) as r:
                    if r.status_code == 307:
                        r.success()
                    else:
                        r.failure(f"unexpected {r.status_code}")
            else:
                token = _TOKENS[random.randrange(len(_TOKENS))]
                with self.client.get(
                    f"/api/links/{_CODES[random.randrange(len(_CODES))]}",
                    headers={"Authorization": f"Bearer {token}"},
                    name="GET /api/links/{code}",
                    catch_response=True,
                ) as r:
                    if r.status_code == 200:
                        r.success()
                    else:
                        r.failure(f"unexpected {r.status_code}")
