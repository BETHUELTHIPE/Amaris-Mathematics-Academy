"""Shared cache version for anonymous, published CMS responses."""
from functools import wraps
from uuid import uuid4

from django.core.cache import caches
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page, never_cache
from redis.exceptions import RedisError

KEY = "published-cms-generation-v2"


def rotate_generation():
    # Existing responses expire normally. No FLUSHDB, no impact on other keys.
    caches["public_content"].set(KEY, uuid4().hex, timeout=None)


def generation():
    store = caches["public_content"]
    existing = store.get(KEY)
    if existing is not None:
        return existing
    candidate = uuid4().hex
    try:
        if store.add(KEY, candidate, timeout=None):
            return candidate
    except (RedisError, OSError):
        return None
    return store.get(KEY)


def public_cache(seconds):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            # Never share a response to a request with a credential or cookie.
            token = None if request.META.get("HTTP_AUTHORIZATION") or request.COOKIES else generation()
            if token is None:
                return never_cache(view)(request, *args, **kwargs)
            # Capture the namespace at request entry. A response that started
            # before a staff edit cannot refill the namespace created after it.
            return cache_page(seconds, cache="public_content", key_prefix=f"public-cms:{token}")(
                view
            )(request, *args, **kwargs)
        return wrapped
    return method_decorator(decorator, name="dispatch")
