"""Which page each signed-in student is on, for the live student list in the admin.

The website tells us the page once a minute while the student is looking at it. Only the page is kept, never
what the student types, and it is deleted after 90 days.
"""

import re
from datetime import timedelta

from django.utils import timezone

from .student_page_models import StudentPageView

KEEP = timedelta(days=90)
ONLINE = timedelta(minutes=2)
SAME_VISIT = timedelta(minutes=5)

SLUG = r"([a-z0-9_-]{1,180})"
# Address, code and how the admin reads it. The first match wins, and an address not named here is "other".
PAGES = tuple(
    (re.compile(pattern), code, label)
    for pattern, code, label in (
        (r"/", "home", "On the home page"),
        (r"/dashboard", "dashboard", "On the dashboard"),
        (rf"/learn/{SLUG}/{SLUG}", "lesson", "In a lesson"),
        (r"/dashboard/ai-math-tutor", "ai_tutor", "In the AI Maths Tutor"),
        (r"/dashboard/library", "library", "In the Library"),
        (r"/dashboard/exam-papers", "exam_papers", "Looking at past exam papers"),
        (r"/dashboard/exam-preparations", "exam_preparation", "Preparing for exams"),
        (r"/dashboard/orders", "orders", "Looking at orders"),
        (r"/dashboard/notifications", "notifications", "Reading notifications"),
        (r"/dashboard/learning-profile", "learning_profile", "On the learning profile"),
        (r"/dashboard/account", "account", "On the account page"),
        (r"/dashboard/complaint-or-suggestion", "support", "On the complaints and suggestions page"),
        (r"/book-online-live-class", "booking", "Booking a live class"),
        (r"/book-online-live-class/.+", "booking_payment", "Paying for a live class"),
        (r"/request-a-video", "video_request", "Asking for a topic video"),
        (r"/request-a-video/.+", "video_payment", "Paying for a topic video"),
        (rf"/checkout/{SLUG}", "checkout", "Paying for a course"),
        (r"/payments/.+", "payment", "Back from paying"),
        (r"/courses", "courses", "Looking at the courses"),
        (rf"/courses/{SLUG}", "course", "Reading about a course"),
        (r"/documents(/.+)?", "documents", "Looking at documents and invoices"),
    )
)
OPENED = {
    "file": "Opened a study file",
    "recording": "Opened a class recording",
    "video": "Opened a requested video",
}
LABELS = {code: label for _, code, label in PAGES} | OPENED | {"other": "On another page of the website"}


def page_of(path):
    path = path.rstrip("/") or "/"
    for pattern, code, _ in PAGES:
        if match := pattern.fullmatch(path):
            named = [part for part in match.groups() if part] if code in ("lesson", "course", "checkout") else []
            return code, "/".join(named)
    return "other", ""


def note_page(student, page, item="", *, now=None):
    now = now or timezone.now()
    recent = StudentPageView.objects.filter(student=student, last_seen_at__gte=now - SAME_VISIT)
    if page in OPENED:
        last = recent.filter(page=page, item=item).order_by("-last_seen_at").first()
    else:
        last = recent.exclude(page__in=OPENED).order_by("-last_seen_at", "-pk").first()
    if last and (last.page, last.item) == (page, item):
        StudentPageView.objects.filter(pk=last.pk).update(last_seen_at=now)
    else:
        StudentPageView.objects.create(student=student, page=page, item=item, opened_at=now, last_seen_at=now)


def forget_old_pages():
    StudentPageView.objects.filter(last_seen_at__lt=timezone.now() - KEEP).delete()
