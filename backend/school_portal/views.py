import hashlib
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_http_methods

from .billing import issue_invoice, paid_school_summary
from .forms import LearnerUploadForm, SchoolRegistrationForm
from .models import LearnerEnrollment, School, SchoolInvoice, SchoolMember, UploadJob
from .tasks import deliver_learner_setup, notify_learner_upload, process_learner_upload
from .uploads import confirm, intake, require_access
from .validation import COLUMNS, UploadFormatError

VERIFY_SALT = "amaris.school-portal.verify-admin.v1"
SPONSOR_SALT = "amaris.school-portal.sponsor-invoice.v1"


def _enabled():
    if not settings.SCHOOLS_PORTAL_ENABLED or settings.SCHOOLS_DEPLOYMENT_ENV != "staging":
        raise Http404


def _limit(request, label, limit):
    # Only a direct peer address is used; unverified forwarding headers are ignored.
    value = hashlib.sha256(request.META.get("REMOTE_ADDR", "unknown").encode()).hexdigest()
    key = f"school-portal:{label}:{value}"
    try:
        if cache.add(key, 1, timeout=600):
            return True
        return cache.incr(key) <= limit
    except Exception:
        return False


def _page(request, **context):
    response = render(request, "school_portal/page.html", context)
    add_never_cache_headers(response)
    response["Referrer-Policy"] = "no-referrer"
    return response


class SchoolLogin(auth_views.LoginView):
    template_name = "school_portal/login.html"
    redirect_authenticated_user = False

    def dispatch(self, request, *args, **kwargs):
        _enabled()
        if request.method == "POST" and not _limit(request, "login", 12):
            return HttpResponse("Please try again later.", status=429)
        return super().dispatch(request, *args, **kwargs)

    def get_default_redirect_url(self):
        return reverse("school_portal:home")


@require_http_methods(["GET", "POST"])
def register(request):
    _enabled()
    if request.method == "POST" and not _limit(request, "register", 6):
        return HttpResponse("Please try again later.", status=429)
    form = SchoolRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not settings.SCHOOLS_PORTAL_EMAIL_ENABLED:
            form.add_error(None, "School email verification is not available yet.")
        else:
            try:
                with transaction.atomic():
                    school = form.save()
                    user = get_user_model().objects.create_user(
                        username=school.admin_email, email=school.admin_email, password=form.cleaned_data["password"]
                    )
                    member = SchoolMember.objects.create(school=school, user=user, email=school.admin_email)
                    digest = hashlib.sha256(member.email.encode()).hexdigest()
                    token = signing.dumps({"member": member.pk, "email": digest}, salt=VERIFY_SALT)
                    link = settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/") + reverse("school_portal:verify", args=[token])
                    transaction.on_commit(
                        lambda: send_mail(
                            "Verify your Amaris school email",
                            "Open this link to verify your school email: " + link,
                            settings.DEFAULT_FROM_EMAIL,
                            [member.email],
                            fail_silently=False,
                        )
                    )
                return _page(
                    request,
                    title="Check your school email",
                    detail="After verification, Amaris checks school ownership before enabling uploads.",
                )
            except IntegrityError:
                form.add_error(None, "The school or contact already has a pending registration.")
    return _page(request, title="Register a school or college", form=form)


@require_http_methods(["GET", "POST"])
def verify(request, token):
    _enabled()
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=24 * 60 * 60)
        member = SchoolMember.objects.get(pk=data["member"], active=True, user__is_active=True)
        if data["email"] != hashlib.sha256(member.email.encode()).hexdigest() or member.email != member.user.email:
            raise Http404
    except (signing.BadSignature, KeyError, ValueError, SchoolMember.DoesNotExist) as exc:
        raise Http404 from exc
    if request.method == "POST":
        SchoolMember.objects.filter(pk=member.pk, verified_at__isnull=True).update(verified_at=timezone.now())
        return _page(
            request,
            title="School email verified",
            detail="Amaris will check school ownership before enabling uploads.",
            login=True,
        )
    return _page(request, title="Verify this school email", verify_action=True)


@require_http_methods(["GET"])
@login_required(login_url="school_portal:login")
def home(request):
    _enabled()
    schools = School.objects.filter(members__user=request.user, members__active=True).distinct()
    return _page(request, title="Your schools", schools=schools)


def _school(request, pk):
    if request.user.is_staff and not getattr(request.user, "is_verified", lambda: False)():
        raise PermissionDenied
    school = get_object_or_404(School, pk=pk)
    try:
        require_access(request.user, school)
    except PermissionDenied as exc:
        raise Http404 from exc
    return school


@require_http_methods(["GET", "POST"])
@login_required(login_url="school_portal:login")
def dashboard(request, pk):
    _enabled()
    school = _school(request, pk)
    form = LearnerUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            job = intake(school=school, uploader=request.user, **form.cleaned_data)
        except UploadFormatError:
            form.add_error(None, "The upload is not valid. Check the file and consent.")
        else:
            if job.status == UploadJob.Status.FAILED:
                _send_job(job)
            return redirect("school_portal:job", school.pk, job.pk)
    return _page(
        request,
        title=school.name,
        form=form,
        school=school,
        jobs=school.uploads.all()[:30],
        learner_count=school.enrollments.count(),
        learners=school.enrollments.select_related("grade").order_by("last_name", "first_name")[:30],
        offer_setup=settings.SCHOOLS_SETUP_LINKS_ENABLED and settings.SCHOOLS_PORTAL_EMAIL_ENABLED,
    )


def _send_job(job):
    if settings.SCHOOLS_PORTAL_EMAIL_ENABLED:
        try:
            notify_learner_upload.apply_async(args=[str(job.pk)], retry=False)
        except Exception:
            # Job state is durable. Staff can dispatch the notice again without reopening the upload.
            pass


@require_http_methods(["GET", "POST"])
@login_required(login_url="school_portal:login")
def job_view(request, pk, job_id):
    _enabled()
    school = _school(request, pk)
    job = get_object_or_404(UploadJob, pk=job_id, school=school)
    if request.method == "POST":
        try:
            confirm(
                job_id=job.pk,
                confirmer=request.user,
                dispatch=lambda key: process_learner_upload.apply_async(args=[key], retry=False),
            )
        except Exception:
            return _page(request, title="Upload saved", detail="The worker is unavailable. Retry confirmation shortly.")
        return redirect("school_portal:job", school.pk, job.pk)
    return _page(request, title="Learner upload preview", job=job, school=school)


@require_http_methods(["GET"])
@login_required(login_url="school_portal:login")
def csv_template(request, pk):
    _enabled()
    _school(request, pk)
    response = HttpResponse(",".join(COLUMNS) + "\r\n", content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="amaris-learner-upload.csv"'
    return response


@require_http_methods(["GET", "POST"])
@login_required(login_url="school_portal:login")
def payments(request, pk):
    _enabled()
    school = _school(request, pk)
    detail = ""
    if request.method == "POST":
        try:
            invoice = issue_invoice(school)
        except ValidationError as exc:
            detail = exc.messages[0]
        else:
            return redirect("school_portal:invoice", school.pk, invoice.pk)
    return _page(
        request,
        title="School billing",
        school=school,
        billing=True,
        detail=detail,
        invoices=school.invoices.order_by("-created_at")[:30],
    )


@require_http_methods(["GET"])
@login_required(login_url="school_portal:login")
def invoice(request, pk, invoice_id):
    _enabled()
    school = _school(request, pk)
    record = get_object_or_404(SchoolInvoice, pk=invoice_id, school=school)
    token = signing.dumps({"invoice": str(record.pk)}, salt=SPONSOR_SALT)
    return _page(
        request,
        title="School invoice",
        invoice=paid_school_summary(record),
        sponsor_link=settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/") + reverse("school_portal:sponsor", args=[token]),
        payfast=_checkout_fields(record),
    )


@require_http_methods(["GET"])
def sponsor(request, token):
    _enabled()
    try:
        value = signing.loads(token, salt=SPONSOR_SALT, max_age=7 * 86400)
        pk = uuid.UUID(value["invoice"])
    except (signing.BadSignature, ValueError, KeyError) as exc:
        raise Http404 from exc
    record = get_object_or_404(SchoolInvoice.objects.select_related("school"), pk=pk)
    return _page(
        request, title="Sponsor a school", invoice=paid_school_summary(record), payfast=_checkout_fields(record)
    )


def _checkout_fields(invoice):
    from .payfast import checkout

    return checkout(invoice)


@require_http_methods(["GET", "POST"])
@login_required(login_url="school_portal:login")
def staff_mfa(request):
    from django_otp import login as otp_login
    from django_otp.forms import OTPTokenForm

    _enabled()
    if not request.user.is_active or not request.user.is_staff:
        raise Http404
    if request.method == "POST" and not _limit(request, "staff-mfa", 10):
        return HttpResponse("Please try again later.", status=429)
    form = OTPTokenForm(request.user, request=request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        otp_login(request, form.get_user().otp_device)
        return redirect("admin:school_portal_school_changelist")
    return _page(request, title="Verify school administration access", form=form)


@require_http_methods(["POST"])
@login_required(login_url="school_portal:login")
def learner_reissue(request, pk, learner_id):
    from .learner_setup import enabled

    if not enabled() or not settings.SCHOOLS_PORTAL_EMAIL_ENABLED:
        raise Http404
    school = _school(request, pk)
    learner = get_object_or_404(LearnerEnrollment, pk=learner_id, school=school, account__isnull=True)
    try:
        deliver_learner_setup.apply_async(args=[str(learner.pk)], kwargs={"reissue": True}, retry=False)
    except Exception:
        return _page(request, title="Setup link request unavailable", detail="Please try again later.")
    return _page(
        request,
        title="Setup link requested",
        detail="If the learner is eligible, Amaris will email a new link. Recent requests are not duplicated.",
    )
