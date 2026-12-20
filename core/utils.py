import re
import secrets
import time
from django.core.cache import cache
from django.utils.html import strip_tags

# Unambiguous alphanumeric alphabet (no 0/O, 1/I/L)
ROOM_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")


def generate_room_code(length: int = 6) -> str:
    """Generate a short, URL-safe, unambiguous room code."""
    return "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(length))


def sanitize_text(value: str, max_length: int = 60) -> str:
    """Strip HTML tags, control chars, collapse whitespace, and truncate."""
    if not isinstance(value, str):
        return ""
    cleaned = strip_tags(value)
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned[:max_length]


def is_rate_limited(key: str, limit: int, window_seconds: int) -> bool:
    """
    Simple cache-backed fixed-window rate limiter.
    Returns True if the caller has exceeded `limit` actions in `window_seconds`.
    """
    now_bucket = int(time.time() // window_seconds)
    cache_key = f"rl:{key}:{now_bucket}"
    try:
        count = cache.get(cache_key, 0)
        if count >= limit:
            return True
        cache.set(cache_key, count + 1, timeout=window_seconds + 2)
        return False
    except Exception:
        # Fail open if cache backend is temporarily unavailable
        return False
