"""Controlled authentication helpers (single cached login, no brute-force retries)."""

from __future__ import annotations

import threading
from typing import Any

from ..config import LoadTestConfig

_TOKEN_LOCK = threading.Lock()
_SHARED_TOKEN: str = ""
_LOGIN_FAILED_PERMANENTLY = False


def reset_shared_auth_cache() -> None:
    global _SHARED_TOKEN, _LOGIN_FAILED_PERMANENTLY
    with _TOKEN_LOCK:
        _SHARED_TOKEN = ""
        _LOGIN_FAILED_PERMANENTLY = False


def obtain_shared_bearer_token(client: Any, cfg: LoadTestConfig) -> str:
    """Return a pre-supplied Bearer token or perform AT MOST ONE controlled login.

    Sharing one test-account JWT across virtual users avoids triggering the `login`
    rate limit (5 req/min) or causing account-lockout noise during load tests.
    """
    global _SHARED_TOKEN, _LOGIN_FAILED_PERMANENTLY
    if cfg.test_user_bearer_token:
        return cfg.test_user_bearer_token
    with _TOKEN_LOCK:
        if _SHARED_TOKEN:
            return _SHARED_TOKEN
        if _LOGIN_FAILED_PERMANENTLY or not cfg.test_user_email or not cfg.test_user_password:
            return ""
        # Backend uses OAuth2PasswordRequestForm (application/x-www-form-urlencoded)
        with client.post(
            "/api/auth/login",
            data={"username": cfg.test_user_email, "password": cfg.test_user_password},
            name="POST /api/auth/login [setup]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                tok = str(resp.json().get("access_token", ""))
                if tok:
                    _SHARED_TOKEN = tok
                    resp.success()
                    return tok
            _LOGIN_FAILED_PERMANENTLY = True
            resp.failure(f"login failed with {resp.status_code} (halting further logins)")
            return ""


def get_current_user_me(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    with client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {bearer_token}"},
        name="GET /api/auth/me",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")
