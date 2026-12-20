from functools import wraps
from django.core.cache import cache
from rest_framework.response import Response


def idempotent_endpoint(ttl_seconds: int = 86400):
    """
    If `Idempotency-Key` header is provided on a POST request, cache the
    response per (user_id, path, key) so safe retries return the same result.
    """

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            key = request.headers.get("Idempotency-Key", "").strip()
            if not key or request.method != "POST":
                return view_func(request, *args, **kwargs)

            uid = request.user.id if request.user.is_authenticated else "anon"
            cache_key = f"idem:{uid}:{request.path}:{key}"
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached["data"], status=cached["status"])

            resp = view_func(request, *args, **kwargs)
            if 200 <= resp.status_code < 300:
                cache.set(cache_key, {"status": resp.status_code, "data": resp.data}, timeout=ttl_seconds)
            return resp

        return _wrapped

    return decorator
