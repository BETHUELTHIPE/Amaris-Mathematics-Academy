"""Live superuser read model: scoped pulse rows and actual stored workflow milestones."""

from datetime import timedelta

from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.http import HttpResponseNotAllowed, JsonResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .math_activity_models import MathTutorActivity
from .math_tutor_assets import MathTutorAsset, MathTutorGeneration
from .math_tutor_presence import TTL_SECONDS
from .math_tutor_presence_models import MathTutorPresence
from .math_tutor_views import paid_workspace_sources

ACTIVITY_HOURS = 24
ACTIVITY_LIMIT = 250
PRESENCE_ROSTER_LIMIT = 50

MILESTONES = (
    ("assigned", "Activity assigned", "started_at"),
    ("writing", "Writing acknowledged", "writing_at"),
    ("submitted", "Photo received", "submitted_at"),
    ("marked", "Activity marked", "marked_at"),
    ("corrected", "Corrections opened", "corrections_at"),
    ("video_saved", "Correction lesson saved", None),
    ("completed", "Completion acknowledged", "completed_at"),
)


def _live_roster(now):
    sources = paid_workspace_sources(OuterRef("student_id"))
    paid = Q(Exists(sources[0])) | Q(Exists(sources[1])) | Q(Exists(sources[2]))
    seen = MathTutorPresence.objects.filter(
        paid,
        student__is_active=True,
        last_seen__gt=now - timedelta(seconds=TTL_SECONDS),
        last_seen__lte=now,
    ).order_by("-last_seen", "student_id")
    # Daily rotating pseudonyms (same day within this dashboard; no raw account IDs).
    secret_scope = "amaris-math-tutor-presence:" + timezone.localtime(now).date().isoformat()
    rows = [
        {
            "learner_ref": "Learner " + salted_hmac(secret_scope, str(student_id), algorithm="sha256").hexdigest()[:12],
            "age_seconds": int((now - last_seen).total_seconds()),
        }
        for student_id, last_seen in seen.values_list("student_id", "last_seen")[:PRESENCE_ROSTER_LIMIT]
    ]
    return seen.count(), rows


def _milestones(now):
    fields = {field.name for field in MathTutorActivity._meta.fields}
    names = [name for _, _, name in MILESTONES if name in fields]
    activities = MathTutorActivity.objects.filter(
        started_at__gt=now - timedelta(hours=ACTIVITY_HOURS),
        started_at__lte=now,
        student__is_active=True,
    ).order_by("-started_at", "pk")
    has_videos = any(field.name == "activity" for field in MathTutorGeneration._meta.fields)
    if has_videos:
        activities = activities.annotate(
            saved_correction=Exists(
                MathTutorAsset.objects.filter(
                    generation__activity_id=OuterRef("pk"),
                    student_id=OuterRef("student_id"),
                    kind=MathTutorAsset.Kind.LESSON,
                    status=MathTutorAsset.Status.READY,
                )
            )
        )
        names.append("saved_correction")
    # Cohort is the most recent assigned starts, not a historical series or raw student data.
    latest = list(activities.values(*names)[: ACTIVITY_LIMIT + 1])
    sample = latest[:ACTIVITY_LIMIT]
    result = []
    for key, label, field in MILESTONES:
        if key == "video_saved":
            field = "saved_correction"
        result.append(
            {
                "key": key,
                "label": label,
                "count": sum(bool(item.get(field)) for item in sample) if field in names else None,
            }
        )
    return result, len(latest) > ACTIVITY_LIMIT


def render_ai_tutor_live(admin_site, request, *, data=False):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    if not data:
        return TemplateResponse(
            request,
            "admin/ai_tutor_live.html",
            {
                **admin_site.each_context(request),
                "title": "AI Tutor live monitor",
            },
            headers={"Cache-Control": "private, no-store"},
        )
    now = timezone.now()
    enabled = bool(
        settings.AMARIS_MATH_TUTOR_PRESENCE_ENABLED
        and settings.AMARIS_MATH_TUTOR_ENABLED
        and settings.AMARIS_MATH_TUTOR_API_KEY
    )
    total, active = _live_roster(now) if enabled else (0, [])
    stages, capped = _milestones(now)
    return JsonResponse(
        {
            "enabled": enabled,
            "as_of": now.isoformat(),
            "window_seconds": TTL_SECONDS,
            "active_count": total,
            "active": active,
            "roster_limit": PRESENCE_ROSTER_LIMIT,
            "milestones": stages,
            "activity_window_hours": ACTIVITY_HOURS,
            "activity_sample_limit": ACTIVITY_LIMIT,
            "activity_sample_capped": capped,
        },
        headers={"Cache-Control": "private, no-store"},
    )
