"""Check the actual staged Django/S3 download path with an isolated paid fixture."""

import hashlib
import os
import re
from decimal import Decimal
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from uuid import uuid4

import django

try:
    inherit_staging_gunicorn()
    django.setup()
except Exception as error:
    raise SystemExit(f"Candidate Library verification failed phase=runtime_environment error={type(error).__name__}") from None

from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentPrincipal
from content.models import Course, CourseCategory, Enrollment, Payment, StudentRecord
from content.student_textbook_views import BY_ID

phase = "frontend"


def get_pdf(location, metadata):
    global phase
    phase = "signed_pdf_host"
    host = urlsplit(location)
    bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
    bucket_endpoints = {f"{bucket}.s3.amazonaws.com", f"{bucket}.s3.eu-north-1.amazonaws.com"}
    if (
        host.scheme != "https"
        or host.hostname not in bucket_endpoints
        or host.username
        or host.password
        or host.port
    ):
        raise RuntimeError("Unexpected textbook download host")
    digest = hashlib.sha256()
    length = 0
    phase = "signed_pdf_headers"
    with urlopen(location, timeout=16) as response:
        if (urlsplit(response.url).hostname not in bucket_endpoints or response.status != 200
                or response.headers.get_content_type() != "application/pdf"):
            raise RuntimeError("The signed textbook did not return a PDF")
        phase = "signed_pdf_bytes"
        if response.read(5) != b"%PDF-":
            raise RuntimeError("The signed textbook has an invalid PDF header")
        length = 5
        digest.update(b"%PDF-")
        while chunk := response.read(128 * 1024):
            length += len(chunk)
            if length > metadata["bytes"]:
                raise RuntimeError("The signed textbook is larger than its catalogue entry")
            digest.update(chunk)
    if length != metadata["bytes"] or digest.hexdigest() != metadata["sha256"]:
        raise RuntimeError("The signed textbook does not match its catalogue entry")


def frontend_anonymous():
    try:
        with urlopen("http://127.0.0.1:3000/dashboard/library/textbooks", timeout=7) as response:
            status = response.status
    except HTTPError as error:
        status = error.code
    if status != 401:
        raise RuntimeError("Candidate frontend did not protect the textbook catalogue")
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *_args, **_kwargs):
            return None
    request = Request("http://127.0.0.1:3000/dashboard/exam-papers",
                      headers={"Host": "51.20.206.175", "X-Forwarded-Proto": "https"})
    try:
        response = build_opener(NoRedirect()).open(request, timeout=7)
    except HTTPError as error:
        response = error
    with response:
        if response.status in (302, 303, 307, 308) and "/login" in response.headers.get("Location", ""):
            return
        if response.status == 200:
            page = response.read(1024 * 1024).decode(errors="replace")
            if re.search(r"(?:NEXT_REDIRECT|http-equiv=.refresh.).{0,150}/login", page, re.I):
                return
    raise RuntimeError("Candidate exam sources did not require verified sign-in")


@override_settings(ALLOWED_HOSTS=["testserver"])
def check_paid_fixture():
    global phase
    phase = "anonymous_routes"
    sample = "caps-caps-mathematics-10-en-learner-pdf"
    catalog = reverse("student-textbooks")
    download = reverse("student-textbook-file", kwargs={"book_id": sample}) + "?mode=download"
    client = APIClient()
    for resource in (catalog, download):
        if client.get(resource, secure=True).status_code != 401:
            raise RuntimeError("A private textbook URL did not deny anonymous access")

    tag = uuid4().hex
    phase = "create_private_paid_fixture"
    with transaction.atomic():
        student = StudentRecord.objects.create(
            supabase_user_id=uuid4(), email=f"library-release-{tag}@example.test",
            first_name="Library", last_name="Staging Fixture",
        )
        category = CourseCategory.objects.create(name="Private QA " + tag, slug="library-qa-" + tag)
        course = Course.objects.create(
            category=category, title="Private QA", slug="library-qa-" + tag,
            short_description="Rollback-only fixture", description="Staging release QA",
            curriculum="Synthetic", academic_level="Test", price=Decimal("1.00"), status=Course.Status.PUBLISHED,
        )
        enrollment = Enrollment.objects.create(student=student, course=course, status=Enrollment.Status.ACTIVE)
        now = timezone.now()
        # A transaction-only ledger fixture. No checkout, provider or email calls.
        Payment.objects.bulk_create([Payment(
            reference="LIBRARY-QA-" + tag, student=student, course=course, enrollment=enrollment,
            provider=Payment.Provider.PAYFAST, amount=Decimal("1.00"),
            status=Payment.Status.PAID, paid_at=now, gateway_verified_at=now,
        )])
        client.force_authenticate(
            user=SupabaseStudentPrincipal(
                student=student, supabase_user_id=str(student.supabase_user_id), email=student.email,
            ),
        )
        phase = "private_paid_order"
        orders = client.get(reverse("student-orders"), secure=True)
        if orders.status_code != 200 or not any(
            row.get("reference") == "LIBRARY-QA-" + tag for row in orders.data
        ):
            raise RuntimeError("The private QA payment was not visible to its own student")
        phase = "textbook_catalogue"
        listing = client.get(catalog, secure=True)
        if listing.status_code != 200 or len(listing.data["books"]) != 80:
            raise RuntimeError("The paid fixture did not receive the staged textbook catalogue")
        if any("key" in book or "sha256" in book for book in listing.data["books"]):
            raise RuntimeError("Private textbook storage metadata was disclosed")
        phase = "signed_textbook_redirect"
        response = client.get(download, secure=True)
        if response.status_code != 302 or "no-store" not in response.headers.get("Cache-Control", ""):
            raise RuntimeError("The paid fixture did not receive a private textbook redirect")
        phase = "signed_pdf_bytes"
        get_pdf(response.headers["Location"], BY_ID[sample])

        phase = "number_patterns_search"
        resources = client.get(reverse("student-library"), {"q": "Number Patterns"}, secure=True)
        if resources.status_code != 200:
            raise RuntimeError("The Library resource search failed for the paid fixture")
        print(f"STAGING_PUBLISHED_NUMBER_PATTERNS_MATCHES={resources.data['count']}", flush=True)
        transaction.set_rollback(True)
    print("STAGING_PAID_FIXTURE_TEXTBOOK_DOWNLOAD_SHA256_VERIFIED", flush=True)


try:
    frontend_anonymous()
    check_paid_fixture()
except Exception as error:
    # Request exceptions can contain temporary signed URLs. Only the error class is safe for release logs.
    cause = error.__cause__
    state = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
    code = f" SQLSTATE={state}" if isinstance(state, str) and re.fullmatch(r"[0-9A-Z]{5}", state) else ""
    raise SystemExit(f"Candidate Library verification failed phase={phase} error={type(error).__name__}{code}") from None
