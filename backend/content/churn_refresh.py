"""Private scheduler handoff. The Airflow process never receives Django database credentials."""

from functools import wraps
from hmac import compare_digest

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from .models import StudentRecord
from .services.churn import refresh_churn_snapshot
from .services.churn_followups import PREFERENCES_SALT, queue_student_churn_followups


def airflow_post(view):
    @csrf_exempt
    @require_POST
    @never_cache
    @wraps(view)
    def authorized(request):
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
        return view(request)

    return authorized


@airflow_post
def churn_refresh(request):
    snapshot, created = refresh_churn_snapshot()
    return JsonResponse({"status": "ready", "created": created, "captured_at": snapshot.captured_at.isoformat()})


@airflow_post
def churn_followups(request):
    return JsonResponse({"queued": queue_student_churn_followups()})


@never_cache
@require_http_methods(["GET", "POST"])
def churn_email_preferences(request, token):
    try:
        student_id = signing.loads(token, salt=PREFERENCES_SALT)
        students = StudentRecord.objects.filter(supabase_user_id=student_id)
        if not students.exists():
            raise Http404
    except (signing.BadSignature, ValidationError, TypeError, ValueError):
        raise Http404 from None
    if request.method == "POST":
        students.update(churn_followups_opted_out=True)
    response = render(request, "student_churn_email_preferences.html", {"saved": request.method == "POST"})
    response["Referrer-Policy"] = "same-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
