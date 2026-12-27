"""The admin's menu groups and the figures on its home page.

Everything here starts from the app list Django has already filtered for the signed-in person,
or checks their permission first, so nothing is shown that they could not open.
"""

from django import template
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_permission_codename
from django.urls import reverse
from django.utils import timezone
from jazzmin.templatetags.jazzmin import get_side_menu

from amaris_cms.airflow_client import is_configured as airflow_configured

register = template.Library()

GROUPS = (
    (
        "Students",
        "fas fa-user-graduate",
        "Who is learning, what they joined and what they asked",
        (
            "content.studentrecord",
            "content.schoolteacher",
            "content.school",
            "content.schoolaccount",
            "content.enrollment",
            "content.contactenquiry",
            "content.studentalert",
            "content.parentcontact",
            "content.progressreport",
            "student_support.studentsupportthread",
            "student_support.studentsupportturn",
        ),
    ),
    (
        "Classes and videos",
        "fas fa-calendar-check",
        "Live classes, recordings and topic videos students asked for",
        (
            "content.liveclassbooking",
            "content.tutoravailabilityslot",
            "content.liveclassrecording",
            "content.bookingadminemail",
            "content.videorequest",
            "content.videorequestdocument",
        ),
    ),
    (
        "Courses and lessons",
        "fas fa-graduation-cap",
        "Everything students learn from",
        (
            "content.course",
            "content.coursecategory",
            "content.coursemodule",
            "content.lesson",
            "content.videoasset",
            "content.youtubelessoncopy",
            "content.resourceasset",
            "content.libraryresource",
            "content.pricingplan",
        ),
    ),
    (
        "Payments",
        "fas fa-credit-card",
        "Money received, invoices and PayFast records",
        (
            "content.payment",
            "content.invoice",
            "content.serviceticket",
            "content.notificationoutbox",
            "content.paymentwebhookevent",
            "content.refund",
            "content.paymentreconciliationrun",
        ),
    ),
    (
        "Tutors",
        "fas fa-chalkboard-teacher",
        "Applications, records and what each tutor may teach",
        (
            "content.tutorrecord",
            "content.tutorapplication",
            "content.tutorapplicationdocument",
            "content.tutorpersonnelrecord",
            "content.tutorteachingscope",
            "content.tutoracademicrecord",
            "content.tutorzoompresence",
        ),
    ),
    (
        "Tutor pay",
        "fas fa-coins",
        "Agreements, earnings, payouts and monthly reports",
        (
            "content.tutorcontract",
            "content.tutorcourseassignment",
            "content.tutorearning",
            "content.tutorpayout",
            "content.tutormonthlyreport",
            "content.tutorpaymentprofile",
        ),
    ),
    (
        "Website",
        "fas fa-globe-africa",
        "The pages and messages visitors see",
        (
            "content.page",
            "content.pagesection",
            "content.navigationitem",
            "content.announcement",
            "content.announcementmedia",
            "content.faq",
            "content.testimonial",
            "marketing.campaignbrief",
            "content.webvitalbucket",
            "content.sitesettings",
        ),
    ),
    (
        "AI Tutor",
        "fas fa-robot",
        "Marks to review and correction notices",
        ("content.mathactivityreview", "content.mathcorrectionreadynotice"),
    ),
    (
        "Staff access",
        "fas fa-user-shield",
        "Who can sign in here and what they may do",
        ("auth.user", "auth.group"),
    ),
)

MONITORING_LABEL = "monitoring"
MONITORING_PAGES = (
    ("Live activity", "amaris_live_activity", "fas fa-chart-line"),
    ("Operations dashboard", "amaris_monitoring_home", "fas fa-heartbeat"),
    ("Student workflow trackers", "amaris_student_workflows", "fas fa-route"),
    ("Tutor Workflows", "amaris_tutor_workflows", "fas fa-chalkboard"),
    ("Video request tracker", "amaris_video_workflow", "fas fa-video"),
    ("AI Tutor live monitor", "ai_tutor_live", "fas fa-robot"),
    ("Automated tasks", "amaris_automated_tasks", "fas fa-cogs"),
    ("Airflow workflow monitor", "amaris_airflow_home", "fas fa-wind"),
    ("Airflow workflow runs", "amaris_airflow_runs", "fas fa-stream"),
)

ATTENTION = (
    ("content.contactenquiry", "status", "new", "New enquiries", "Waiting for a first answer"),
    ("content.liveclassbooking", "status", "requested", "Class requests", "Waiting for the tutor to accept"),
    ("content.liveclassbooking", "status", "payment_review", "Class payments to check", "Paid, but not confirmed"),
    ("content.videorequest", "status", "queued", "Videos to assign", "Paid and waiting for a tutor"),
    ("content.videorequest", "status", "payment_review", "Video payments to check", "Paid, but not confirmed"),
    ("content.tutorapplication", "status", "submitted", "Tutor applications", "Not reviewed yet"),
)


def _monitoring_group(app):
    models = list(app["models"])
    known = {model["url"] for model in models}
    # Airflow is optional: offer only the pages it has data for.
    hidden = set()
    if not airflow_configured():
        hidden.add("amaris_airflow_home")
    if not settings.AIRFLOW_DASHBOARD_DATABASE_URL:
        hidden.add("amaris_airflow_runs")
    pages = [(name, reverse(f"admin:{route}"), icon) for name, route, icon in MONITORING_PAGES if route not in hidden]
    icons = {url: icon for _, url, icon in pages}
    for model in models:
        model["icon"] = icons.get(model["url"], model["icon"])
    models += [{"name": name, "url": url, "icon": icon} for name, url, icon in pages if url not in known]
    order = [url for _, url, _ in pages]
    models.sort(key=lambda model: order.index(model["url"]) if model["url"] in order else len(order))
    return {
        "name": "Monitoring",
        "icon": "fas fa-chart-line",
        "description": "Whether the website, its jobs and its workflows are healthy",
        "models": models,
    }


@register.simple_tag(takes_context=True)
def admin_menu(context):
    """Every record type this person can open, in groups named for the work they belong to."""
    available = get_side_menu(context)
    records = {
        model["model_str"]: model
        for app in available
        if app["app_label"] != MONITORING_LABEL
        for model in app["models"]
        if model.get("model_str")
    }
    menu = []
    for name, icon, description, keys in GROUPS:
        models = [records.pop(key) for key in keys if key in records]
        if models:
            menu.append({"name": name, "icon": icon, "description": description, "models": models})
    if records:
        # A record type nobody has placed in a group yet must still be reachable.
        menu.append(
            {
                "name": "Other records",
                "icon": "fas fa-folder",
                "description": "Records not in a group yet",
                "models": list(records.values()),
            }
        )
    menu += [_monitoring_group(app) for app in available if app["app_label"] == MONITORING_LABEL]
    return menu


def _may_view(user, model):
    return any(
        user.has_perm(f"{model._meta.app_label}.{get_permission_codename(action, model._meta)}")
        for action in ("view", "change")
    )


@register.simple_tag(takes_context=True)
def attention_items(context):
    """Work waiting for a person. Each figure opens the list it was counted from."""
    user = context["request"].user
    items = []
    for label, field, value, title, detail in ATTENTION:
        model = apps.get_model(label)
        if not _may_view(user, model):
            continue
        changelist = reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist")
        items.append(
            {
                "title": title,
                "detail": detail,
                "count": model.objects.filter(**{field: value}).count(),
                "url": f"{changelist}?{field}__exact={value}",
            }
        )
    return items


@register.simple_tag(takes_context=True)
def next_live_classes(context, limit=5):
    """Confirmed classes that have not finished, soonest first. None when the person may not see bookings."""
    model = apps.get_model("content.liveclassbooking")
    if not _may_view(context["request"].user, model):
        return None
    return list(
        model.objects.filter(status=model.Status.CONFIRMED, slot__ends_at__gt=timezone.now())
        .select_related("student", "slot__tutor")
        .order_by("slot__starts_at")[:limit]
    )


@register.simple_tag(takes_context=True)
def latest_payments(context, limit=5):
    """The newest course payments. None when the person may not see payments."""
    model = apps.get_model("content.payment")
    if not _may_view(context["request"].user, model):
        return None
    return list(model.objects.select_related("student", "course").order_by("-created_at")[:limit])
