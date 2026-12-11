"""Superuser dashboards for the most recent Airflow snapshot."""

from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Subquery
from django.http import HttpResponseNotAllowed
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone

from .churn_models import ChurnAssessment, ChurnSnapshot, StudentChurnFollowup
from .services.churn import REFRESH_HOURS, STUDENT_SIGNALS, TUTOR_SIGNALS
from .services.churn_followups import FOLLOWUP_INTERVAL

PAGES = {
    "student": (
        "Students Customer Churn",
        "Active student accounts with a recorded, verified purchase or paid booking.",
        STUDENT_SIGNALS,
        "content_studentrecord_change",
    ),
    "tutor": (
        "Tutors Churn",
        "Active accounts in the Tutors group. Approved leave excuses inactivity and availability signals.",
        TUTOR_SIGNALS,
        "auth_user_change",
    ),
}


def render_churn(site, request, cohort):
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])

    title, description, signals, detail_view = PAGES[cohort]
    latest = ChurnSnapshot.objects.order_by("-captured_at").first()
    bands = ChurnAssessment.Band
    band = request.GET.get("band", "")
    if band not in bands.values:
        band = ""
    context = {
        **site.each_context(request),
        "title": title,
        "description": description,
        "cohort": cohort,
        "followups_enabled": settings.AMARIS_CHURN_FOLLOWUPS_ENABLED,
        "snapshot": latest,
        "refresh_hours": REFRESH_HOURS,
        "band": band,
        "band_choices": bands.choices,
        "other_url": reverse(f"admin:amaris_{'tutor' if cohort == 'student' else 'student'}_churn"),
        "other_title": PAGES["tutor" if cohort == "student" else "student"][0],
    }
    if latest:
        report = latest.summary[cohort]
        totals = report["bands"]
        total = report["total"]
        assessments = latest.assessments.filter(**{f"{cohort}__isnull": False}).select_related(cohort)
        if cohort == "student":
            followups = StudentChurnFollowup.objects.filter(student_id=OuterRef("student_id"))
            pending = followups.filter(closed_at__isnull=True)
            assessments = assessments.annotate(
                last_followup=Subquery(
                    followups.filter(student_sent_at__isnull=False)
                    .order_by("-student_sent_at")
                    .values("student_sent_at")[:1]
                ),
                followup_pending=Exists(pending),
                followup_copy_pending=Exists(pending.filter(student_sent_at__isnull=False)),
            )
        if band:
            assessments = assessments.filter(band=band)
        page = Paginator(assessments.order_by("-score", "pk"), 30).get_page(request.GET.get("page"))
        rows = []
        for record in page:
            account = getattr(record, cohort)
            name = f"{account.first_name} {account.last_name}".strip() or f"{cohort.title()} #{account.pk}"
            rows.append(
                {
                    "name": name,
                    "url": reverse(f"admin:{detail_view}", args=[account.pk]),
                    "band": record.band,
                    "label": record.get_band_display(),
                    "score": record.score,
                    "signals": [signals[key][1] for key in record.signals if key in signals],
                    "followup": _followup_status(record, account) if cohort == "student" else None,
                }
            )

        # Use the latest completed observation on each South African calendar day.
        daily = {}
        since = latest.captured_at - timedelta(days=13)
        history = ChurnSnapshot.objects.filter(captured_at__range=(since, latest.captured_at)).order_by("captured_at")
        for snapshot in history:
            data = snapshot.summary[cohort]
            if data["total"]:
                high = data["bands"][bands.HIGH]
                daily[timezone.localdate(snapshot.captured_at)] = round(high * 100 / data["total"])
        context.update(
            {
                "stale": timezone.now() - latest.captured_at > timedelta(hours=REFRESH_HOURS + 2),
                "total": total,
                "distribution": [(value, label, totals[value]) for value, label in bands.choices],
                "chart_max": max(total, 1),
                "signals": [
                    (label, explanation, report["signals"].get(key, 0))
                    for key, (_score, label, explanation) in signals.items()
                ],
                "trend": daily.items(),
                "rows": rows,
                "page": page,
                "previous_url": (
                    "?" + urlencode({"band": band, "page": page.previous_page_number()}) if page.has_previous() else ""
                ),
                "next_url": "?" + urlencode({"band": band, "page": page.next_page_number()}) if page.has_next() else "",
            }
        )
    return TemplateResponse(request, "admin/amaris_churn.html", context)


def _followup_status(record, student):
    if record.followup_copy_pending:
        label = "Admin copy pending"
    elif student.churn_followups_opted_out:
        label = "Opted out"
    elif record.followup_pending:
        label = "Queued"
    elif record.band != ChurnAssessment.Band.HIGH:
        label = "Risk below email threshold"
    elif record.last_followup and record.last_followup + FOLLOWUP_INTERVAL > timezone.now():
        label = "Waiting for the next 14-day check-in"
    else:
        label = "Eligible at the next review"
    return {"label": label, "last_sent": record.last_followup}
