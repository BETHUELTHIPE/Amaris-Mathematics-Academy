"""Private weekly report generation, storage and delivery on an explicit residency gate."""

import hashlib
import logging
import os
import re
from contextlib import ExitStack
from datetime import timedelta
from email import encoders
from email.mime.base import MIMEBase
from pathlib import PurePosixPath
from tempfile import TemporaryFile
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files import File
from django.core.files.storage import storages
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from storages.backends.s3 import S3Storage

from amaris_cms.email_letterhead import build_email

from .models import ActivityEvent, UploadJob
from .report_workbooks import FILENAMES, LOCAL, ReportEvent, build_workbooks, complete_artifact_set, weekly_period
from .reports_models import ReportNotificationLog, ReportRun
from .tutor_csv import normalized_cell
from .validation import is_minor

logger = logging.getLogger(__name__)
REGION = "af-south-1"
MAX_ATTEMPTS = 4  # Initial attempt plus three retries.
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_MIME = "text/csv"


class ReportUnavailable(ImproperlyConfigured):
    pass


def _setting(name, default=None):
    return getattr(settings, "SCHOOLS_REPORTS_" + name, default)


def _host_allowed(value, region):
    if value is None:
        return True
    url = urlsplit(value)
    return (
        url.scheme == "https"
        and url.hostname in {f"s3.{region}.amazonaws.com", f"s3-{region}.amazonaws.com"}
        and not url.username
        and not url.password
        and not url.path.rstrip("/")
        and not url.query
        and not url.fragment
        and url.port in (None, 443)
    )


def report_storage(*, allow_synthetic_sink=False, check_region=False):
    """Use real data only with explicitly verified local compute/database/storage."""
    if not _setting("ENABLED", False):
        raise ReportUnavailable("Weekly institution reports are disabled.")
    synthetic = _setting("SYNTHETIC_ONLY", True)
    stage = getattr(settings, "SCHOOLS_DEPLOYMENT_ENV", "")
    region = _setting("REGION", "")
    if synthetic and stage != "staging":
        raise ReportUnavailable("Synthetic reporting is confined to staging.")
    if not synthetic and (
        region != REGION
        or os.environ.get("AWS_REGION") != REGION
        or getattr(settings, "SCHOOLS_ACTIVITY_DATA_REGION", "") != REGION
        or not _setting("RESIDENCY_VERIFIED", False)
    ):
        raise ReportUnavailable("Real-data reporting requires verified South African residency.")
    if "school_reports" not in settings.STORAGES:
        raise ReportUnavailable("The named school reports storage is not configured.")
    storage = storages["school_reports"]
    if synthetic and allow_synthetic_sink and _setting("ALLOW_TEST_STORAGE", False):
        from django.core.files.storage import InMemoryStorage

        if isinstance(storage, InMemoryStorage):
            return storage
    keys = getattr(storage, "object_parameters", {})
    if (
        not isinstance(storage, S3Storage)
        or storage.region_name != region
        or region not in {"eu-north-1", REGION}
        or not _host_allowed(storage.endpoint_url, region)
        or storage.custom_domain
        or storage.location
        or storage.default_acl is not None
        or not storage.querystring_auth
        or not storage.file_overwrite
        or storage.signature_version != "s3v4"
        or keys.get("ServerSideEncryption") != "aws:kms"
        or not str(keys.get("SSEKMSKeyId", "")).startswith(f"arn:aws:kms:{region}:")
    ):
        raise ReportUnavailable("Use a dedicated regional private S3 report store with SSE-KMS.")
    if check_region:
        actual = storage.connection.meta.client.get_bucket_location(Bucket=storage.bucket_name)["LocationConstraint"]
        if actual != region:
            raise ReportUnavailable("The reporting bucket is in an unexpected AWS region.")
    return storage


def _events(start, end):
    from .activity import RESULTS, STUDENT_EVENTS, TUTOR_EVENTS

    students = Q(
        role="STUDENT",
        learner__isnull=False,
        learner__account_id=F("user_id"),
        learner__school__approved_at__isnull=False,
        learner__school__exam_body_verified_at__isnull=False,
        learner__upload__school_id=F("learner__school_id"),
        learner__upload__status=UploadJob.Status.SUCCEEDED,
    )
    tutors = Q(role="TUTOR")
    if _setting("SYNTHETIC_ONLY", True):
        students &= Q(learner__school__admin_email__iendswith="@example.test") & (
            Q(learner__learner_email__iendswith="@example.test")
            | (Q(learner__learner_email__isnull=True) & Q(learner__parent_email__iendswith="@example.test"))
        )
        tutors &= Q(user__email__iendswith="@example.test")
    events = (
        ActivityEvent.objects.filter(students | tutors, occurred_at__gte=start, occurred_at__lt=end)
        .select_related(
            "user",
            "user__tutor_report_contact",
            "user__amaris_tutor_profile",
            "learner__grade",
            "learner__school",
            "learner__upload",
        )
        .order_by("occurred_at", "pk")
    )
    today = timezone.now().astimezone(LOCAL).date()
    for item in events.iterator(chunk_size=2000):
        learner = item.learner if item.role == "STUDENT" else None
        if learner and (
            is_minor(learner.date_of_birth, as_of=today)
            or is_minor(learner.date_of_birth, as_of=item.occurred_at.astimezone(LOCAL).date())
        ):
            upload = learner.upload
            if not (
                upload.confirmed_at
                and upload.confirmed_by_id
                and upload.consent_at
                and upload.consent_version
                and upload.confirmed_at <= item.occurred_at
                and upload.consent_at <= item.occurred_at
            ):
                continue
        allowed = STUDENT_EVENTS if learner else TUTOR_EVENTS
        object_type = allowed.get(item.event_type)
        if object_type is None or item.object_type != object_type or item.result not in RESULTS:
            continue
        if item.object_ref and not re.fullmatch(
            r"(?:[1-9][0-9]{0,18}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", item.object_ref
        ):
            continue
        if bool(object_type) != bool(item.object_ref):
            continue
        profile = getattr(item.user, "amaris_tutor_profile", None) if not learner else None
        identity = str(learner.pk if learner else (profile.pk if profile else item.user_id))
        name = f"{learner.first_name} {learner.last_name}" if learner else item.user.get_full_name()
        if profile is not None:
            name = str(profile)
        institution = learner.school.name if learner else ""
        if _setting("SYNTHETIC_ONLY", True):
            # A fixture stamp is necessary but is not permission to render arbitrary names.
            name = f"Test {item.role.lower()} {identity[:8]}"
            institution = "Test institution" if learner else ""
        contact = {}
        if not learner:
            if _setting("SYNTHETIC_ONLY", True):
                contact = dict(
                    first_name="Test", surname=f"Tutor {identity[:8]}", email=f"tutor-{identity[:8]}@example.test"
                )
            else:
                linked = getattr(item.user, "tutor_report_contact", None)
                if profile is not None:
                    contact = dict(
                        first_name=profile.name,
                        surname=profile.surname,
                        cell=normalized_cell(profile.cell),
                        email=profile.email,
                    )
                else:
                    contact = dict(
                        first_name=item.user.first_name,
                        surname=item.user.last_name,
                        cell=normalized_cell(linked.cell if linked else ""),
                        email=item.user.email,
                    )
        yield ReportEvent(
            role=item.role,
            identity=identity,
            name=name,
            event_type=item.event_type,
            object_label=f"{item.object_type} {item.object_ref}".strip(),
            occurred_at=item.occurred_at,
            duration=item.duration_seconds,
            score=item.score,
            result=item.result,
            grade=learner.grade.label if learner else "",
            institution=institution,
            students=item.students_affected,
            **contact,
        )


def _keys(period_end):
    root = "reports/" + period_end.astimezone(LOCAL).date().isoformat()
    return {kind: f"{root}/{filename}" for kind, filename in FILENAMES.items()}


def _write_bundle(run, storage):
    keys = _keys(run.period_end)
    with ExitStack() as stack:
        streams = {kind: stack.enter_context(TemporaryFile(mode="w+b")) for kind in FILENAMES}
        figures = build_workbooks(
            _events(run.period_start, run.period_end),
            _events(run.period_start - timedelta(days=7), run.period_start),
            streams,
            max_rows=_setting("MAX_ROWS", 100_000),
        )
        artifacts = {}
        for kind, raw in streams.items():
            length = raw.seek(0, 2)
            if length <= 0 or length > _setting("MAX_FILE_BYTES", 100 * 1024 * 1024):
                raise ValueError("Invalid XLSX workbook size.")
            raw.seek(0)
            h = hashlib.sha256()
            for part in iter(lambda stream=raw: stream.read(1024 * 1024), b""):
                h.update(part)
            raw.seek(0)
            file = File(raw, name=FILENAMES[kind])
            file.content_type = CSV_MIME if kind == "tutors-csv" else MIME
            saved = storage.save(keys[kind], file)
            if saved != keys[kind]:
                raise ValueError("Report store must preserve the exact released key.")
            artifacts[kind] = {"key": saved, "sha256": h.hexdigest(), "size_bytes": length}
        return artifacts, figures


def generate_weekly_report(*, now=None, friday=None):
    """Serialize each week with a database lock. No partial manifest is released."""
    now = now or timezone.now()
    storage = report_storage(allow_synthetic_sink=True)
    start, end = weekly_period(now, friday=friday)
    run, _ = ReportRun.objects.get_or_create(
        report_type="WEEKLY",
        period_start=start,
        defaults={"period_end": end},
    )
    with transaction.atomic():
        run = ReportRun.objects.select_for_update().get(pk=run.pk)
        if run.status == ReportRun.Status.SUCCEEDED or run.attempts >= MAX_ATTEMPTS:
            return run
        if run.next_retry_at and run.next_retry_at > now:
            return run
        run.attempts += 1
        run.next_retry_at = None
        try:
            with transaction.atomic():
                report_storage(allow_synthetic_sink=True, check_region=True)
                run.artifacts, run.figures = _write_bundle(run, storage)
                run.counts = {role: values["rows"] for role, values in run.figures.items()}
                run.status = ReportRun.Status.SUCCEEDED
                run.failure_code = ""
                run.finished_at = timezone.now()
                _queue_notices(run, ("STUDENT", "TUTOR"))
        except Exception:
            logger.warning("A school weekly report attempt failed.")
            run.artifacts, run.figures, run.counts = {}, {}, {}
            run.failure_code = "report_build_or_storage_failed"
            run.status = ReportRun.Status.FAILED
            run.finished_at = timezone.now()
            if run.attempts < MAX_ATTEMPTS:
                run.next_retry_at = now + timedelta(seconds=60 * (2 ** (run.attempts - 1)))
            else:
                _queue_notices(run, ("FAILURE",))
        run.save(
            update_fields=(
                "attempts",
                "next_retry_at",
                "artifacts",
                "figures",
                "counts",
                "status",
                "failure_code",
                "finished_at",
            )
        )
        return run


def _recipients():
    if not _setting("EMAIL_ENABLED", False):
        return set()
    synthetic = _setting("SYNTHETIC_ONLY", True)
    if synthetic and settings.EMAIL_BACKEND not in (
        "django.core.mail.backends.locmem.EmailBackend",
        "django.core.mail.backends.smtp.EmailBackend",
    ):
        return set()
    if (
        synthetic
        and settings.EMAIL_BACKEND.endswith(".smtp.EmailBackend")
        and settings.EMAIL_HOST not in ("127.0.0.1", "::1")
    ):
        return set()
    override = _setting("RECIPIENTS", [])
    restricted = bool(override)
    if isinstance(override, str):
        override = override.split(",")
    override = {value.strip().casefold() for value in override if isinstance(value, str) and value.strip()}
    addresses = set()
    for value in get_user_model().objects.filter(is_active=True, is_superuser=True).values_list("email", flat=True):
        value = value.strip().casefold()
        if (restricted and value not in override) or (synthetic and not value.endswith("@example.test")):
            continue
        try:
            validate_email(value)
        except ValidationError:
            continue
        addresses.add(value)
    return addresses


def _queue_notices(run, audiences):
    for address in sorted(_recipients()):
        for audience in audiences:
            ReportNotificationLog.objects.get_or_create(run=run, audience=audience, address=address)


def _origin():
    origin = _setting("ADMIN_ORIGIN", "").rstrip("/")
    url = urlsplit(origin)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.path
        or url.query
        or url.fragment
    ):
        raise ReportUnavailable("Configure the HTTPS Django Admin origin.")
    return origin


def dispatch_report_notices(run):
    """One SMTP attempt per outbox row. Ambiguous transport failures never replay."""
    if not _setting("ENABLED", False) or not _setting("EMAIL_ENABLED", False):
        return
    allowed = _recipients()
    url = _origin() + reverse("admin:school_portal_reportrun_change", args=[run.pk])
    for pk in run.notifications.filter(status=ReportNotificationLog.Status.PENDING).values_list("pk", flat=True):
        with transaction.atomic():
            notice = ReportNotificationLog.objects.select_for_update().get(pk=pk)
            if notice.status != ReportNotificationLog.Status.PENDING:
                continue
            if notice.address not in allowed:
                notice.status = ReportNotificationLog.Status.CANCELLED
                notice.save(update_fields=("status",))
                continue
            failure = notice.audience == "FAILURE"
            if (
                failure != (run.status == ReportRun.Status.FAILED)
                or (failure and run.attempts < MAX_ATTEMPTS)
                or (not failure and not complete_artifact_set(run.artifacts))
            ):
                continue
            start = run.period_start.astimezone(LOCAL).date()
            end = (run.period_end.astimezone(LOCAL) - timedelta(days=1)).date()
            role = notice.audience.title() + "s"
            subject = "Amaris weekly report failed" if failure else f"Amaris weekly activity report: {role}"
            figures = run.figures.get(notice.audience, {})
            lines = [f"Week: {start} to {end} (South African time)."]
            if failure:
                lines.append("The report did not complete after four attempts. Review the run in Django Admin.")
            else:
                lines.extend(
                    [
                        f"Rows: {figures['rows']}; logins: {figures['logins']}; "
                        f"active users: {figures['active_users']}.",
                        f"Total recorded time: {figures['total_seconds']} seconds.",
                    ]
                )
            plain = "\n".join([*lines, f"Open the private Django Admin report: {url}"])
            mail = build_email(
                subject,
                plain,
                settings.DEFAULT_FROM_EMAIL,
                [notice.address],
                action_url=url,
                action_label="Open Django Admin report",
            )
            if (
                notice.audience == "TUTOR"
                and _setting("SYNTHETIC_ONLY", True)
                and _setting("ATTACH_SYNTHETIC_TUTOR_CSV", False)
                and notice.address.casefold().endswith("@example.test")
                and "tutors-csv" in run.artifacts
            ):
                artifact = run.artifacts["tutors-csv"]
                key = _keys(run.period_end)["tutors-csv"]
                if key != artifact["key"] or not 0 < artifact["size_bytes"] <= 1024 * 1024:
                    raise ReportUnavailable("Unexpected staging tutor CSV attachment.")
                storage = report_storage(allow_synthetic_sink=True)
                with storage.open(key, "rb") as handle:
                    data = handle.read(artifact["size_bytes"] + 1)
                if len(data) != artifact["size_bytes"] or hashlib.sha256(data).hexdigest() != artifact["sha256"]:
                    raise ReportUnavailable("Staging tutor CSV checksum mismatch.")
                attachment = MIMEBase("text", "csv", charset="utf-8")
                attachment.set_payload(data)
                encoders.encode_base64(attachment)
                attachment.add_header("Content-Disposition", "attachment", filename=FILENAMES["tutors-csv"])
                mail.attach(attachment)
            notice.status = ReportNotificationLog.Status.SENDING
            notice.save(update_fields=("status",))
        try:
            accepted = mail.send(fail_silently=False)
        except Exception:
            logger.warning("School report SMTP submission outcome is uncertain.")
            continue
        notice.status = ReportNotificationLog.Status.SENT if accepted == 1 else ReportNotificationLog.Status.FAILED
        notice.accepted_at = timezone.now() if accepted == 1 else None
        notice.save(update_fields=("status", "accepted_at"))


def signed_report_download(run, kind):
    if (
        run.status != ReportRun.Status.SUCCEEDED
        or not complete_artifact_set(run.artifacts)
        or kind not in run.artifacts
        or kind not in FILENAMES
    ):
        raise ReportUnavailable("This report is unavailable.")
    key = run.artifacts[kind]["key"]
    if key != _keys(run.period_end)[kind] or PurePosixPath(key).name != FILENAMES[kind]:
        raise ReportUnavailable("Unexpected report path.")
    storage = report_storage()
    url = storage.url(
        key,
        expire=300,
        parameters={
            "ResponseContentDisposition": f'attachment; filename="{FILENAMES[kind]}"',
            "ResponseContentType": CSV_MIME if kind == "tutors-csv" else MIME,
            "ResponseCacheControl": "private, no-store",
        },
    )
    signed = urlsplit(url)
    query = parse_qs(signed.query)
    if (
        signed.scheme != "https"
        or signed.username
        or signed.password
        or query.get("X-Amz-Expires") != ["300"]
        or not query.get("X-Amz-Signature")
        or f"/{storage.region_name}/s3/aws4_request" not in query.get("X-Amz-Credential", [""])[0]
    ):
        raise ReportUnavailable("Expected a five-minute regional private report link.")
    return key, url
