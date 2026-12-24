"""Cached SVG/PNG QR code generation using pure-Python `segno` (zero C dependencies)."""

from __future__ import annotations

import io
from collections import OrderedDict

import segno

from ..core.config import settings
from ..monitoring.metrics import QR_GENERATIONS_TOTAL

_qr_cache: OrderedDict[tuple[str, str, int], bytes] = OrderedDict()


def render_qr_code(url: str, *, fmt: str = "svg", size: int = 256) -> tuple[bytes, str]:
    norm_fmt = "png" if fmt.lower() == "png" else "svg"
    clamped_size = max(64, min(1024, size))
    cache_key = (url, norm_fmt, clamped_size)
    media_type = "image/png" if norm_fmt == "png" else "image/svg+xml"

    cached = _qr_cache.get(cache_key)
    if cached is not None:
        _qr_cache.move_to_end(cache_key)
        QR_GENERATIONS_TOTAL.labels(norm_fmt, "hit").inc()
        return cached, media_type

    qr = segno.make(url, error="m")
    # Convert target pixel width to integer module scale (approx 29-37 modules + border)
    scale = max(2, min(20, clamped_size // 32))
    buf = io.BytesIO()
    qr.save(buf, kind=norm_fmt, scale=scale, border=2)
    payload = buf.getvalue()

    _qr_cache[cache_key] = payload
    while len(_qr_cache) > settings.qr_cache_max_size:
        _qr_cache.popitem(last=False)

    QR_GENERATIONS_TOTAL.labels(norm_fmt, "miss").inc()
    return payload, media_type


def clear_qr_cache() -> None:
    _qr_cache.clear()
