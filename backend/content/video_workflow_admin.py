"""Read-only operational view of the existing requested-video records."""

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseNotAllowed
from django.template.response import TemplateResponse
from django.urls import reverse

from .models import VideoRequest
from .services.video_request_access import playback_is_enabled


def _milestones(item):
    paid = bool(item.gateway_verified_at and item.amount > 0)
    approved = item.status == VideoRequest.Status.READY and item.video_ready_at is not None
    if item.status == VideoRequest.Status.PAYMENT_REVIEW:
        payment = "Needs payment review"
    else:
        payment = "Verified" if paid else "Not verified"
    if item.video_external_id.strip() and item.video_provider == VideoRequest.VideoProvider.DIRECT:
        source = "Private upload reference recorded"
    elif item.video_external_id.strip() and item.video_provider == VideoRequest.VideoProvider.YOUTUBE:
        source = "YouTube reference recorded"
    elif item.video_external_id.strip() and item.video_provider in VideoRequest.VideoProvider.values:
        source = f"{item.get_video_provider_display()} video chosen"
    else:
        source = "No supported video reference"
    if approved:
        approval = "Marked ready"
    elif item.status == VideoRequest.Status.READY:
        approval = "Ready timestamp not recorded"
    else:
        approval = "Not marked ready"
    return (
        (payment, item.gateway_verified_at if paid else None),
        (item.tutor_display_name if item.assigned_tutor_id else "Not assigned", None),
        (source, None),
        (approval, item.video_ready_at if approved else None),
        ("Enabled for requester" if playback_is_enabled(item) else "Not enabled", None),
    )


def render_video_workflow(site, request):
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])

    statuses = VideoRequest.Status.choices
    status = request.GET.get("status", "")
    if status not in VideoRequest.Status.values:
        status = ""
    reference = request.GET.get("ref", "").strip()[:120]
    requests = (
        VideoRequest.objects.select_related("student", "assigned_tutor")
        .only(
            "reference",
            "ticket_number",
            "status",
            "amount",
            "gateway_verified_at",
            "video_provider",
            "video_external_id",
            "video_ready_at",
            "student__first_name",
            "student__last_name",
            "assigned_tutor__first_name",
            "assigned_tutor__last_name",
            "assigned_tutor__username",
        )
        .order_by("-created_at", "-pk")
    )
    if status:
        requests = requests.filter(status=status)
    if reference:
        requests = requests.filter(Q(reference=reference) | Q(ticket_number=reference))

    page = Paginator(requests, 30).get_page(request.GET.get("page", "1"))
    rows = [
        {
            "reference": item.ticket_number or item.reference,
            "record_url": reverse("admin:content_videorequest_change", args=[item.pk]),
            "student_name": " ".join(filter(None, (item.student.first_name, item.student.last_name))),
            "status": item.get_status_display(),
            "milestones": _milestones(item),
        }
        for item in page
    ]
    request.current_app = site.name
    return TemplateResponse(
        request,
        "admin/amaris_video_workflow.html",
        {
            **site.each_context(request),
            "title": "Student video request tracker",
            "rows": rows,
            "page_obj": page,
            "status_choices": statuses,
            "selected_status": status,
            "reference": reference,
        },
    )
