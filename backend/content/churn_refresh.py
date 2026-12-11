"""Private scheduler handoff. The Airflow process never receives Django database credentials."""

from hmac import compare_digest

from django.conf import settings
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .services.churn import refresh_churn_snapshot


@csrf_exempt
@require_POST
@never_cache
def churn_refresh(request):
    key = settings.AMARIS_CHURN_REFRESH_KEY
    supplied = request.headers.get("X-Amaris-Churn-Key", "")
    if (
        request.META.get("REMOTE_ADDR") not in ("127.0.0.1", "::1")
        or request.headers.get("X-Forwarded-For")
        or request.headers.get("Forwarded")
        or len(key) < 32
        or not compare_digest(key.encode(), supplied.encode())
    ):
        raise Http404
    snapshot, created = refresh_churn_snapshot()
    return JsonResponse({"status": "ready", "created": created, "captured_at": snapshot.captured_at.isoformat()})
