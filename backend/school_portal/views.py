import hashlib
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_http_methods

from amaris_cms.email_letterhead import send_mail

from .billing import issue_invoice, paid_school_summary
from .directory import autocomplete, display_result
from .forms import LearnerUploadForm, SchoolRegistrationForm
from .institutions import grant_member_access, register_claim, request_access
from .models import DirectoryEntry, Institution, LearnerEnrollment, SchoolInvoice, SchoolMember, UploadJob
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
    response["Referrer-Policy"] = "same-origin"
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
            form.add_error(None, "Institution email verification is not available yet.")
        else:
            try:
                with transaction.atomic():
                    member = register_claim(form.cleaned_data)
                    digest = hashlib.sha256(member.email.encode()).hexdigest()
                    token = signing.dumps({"member": member.pk, "email": digest}, salt=VERIFY_SALT)
                    link = settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/") + reverse("school_portal:verify", args=[token])
                    transaction.on_commit(lambda: _registration_mail(member, link, form.cleaned_data["unlisted"]))
                return _page(
                    request,
                    title="Check your school email",
                    detail="After verification, an authorized administrator must approve access.",
                )
            except (IntegrityError, ValidationError) as exc:
                form.add_error(
                    None,
                    (
                        exc.messages[0]
                        if isinstance(exc, ValidationError)
                        else "The institution or contact already has a pending registration."
                    ),
                )
    selected = getattr(form, "cleaned_data", {}).get("directory_entry")
    return _page(
        request,
        title="Register a school or college",
        registration_form=form,
        selected_directory_label=display_result(selected)["label"] if selected else "",
    )


@require_http_methods(["GET", "POST"])
def verify(request, token):
    _enabled()
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=24 * 60 * 60)
        member = SchoolMember.objects.get(pk=data["member"], user__is_active=True)
        if data["email"] != hashlib.sha256(member.email.encode()).hexdigest() or member.email != member.user.email:
            raise Http404
    except (signing.BadSignature, KeyError, ValueError, SchoolMember.DoesNotExist) as exc:
        raise Http404 from exc
    if request.method == "POST":
        SchoolMember.objects.filter(pk=member.pk, verified_at__isnull=True).update(verified_at=timezone.now())
        return _page(
            request,
            title="Institution email verified",
            detail="An Amaris administrator checks first claims. The verified owner reviews requests to join.",
            login=True,
        )
    return _page(request, title="Verify this school email", verify_action=True)


@require_http_methods(["GET"])
@login_required(login_url="school_portal:login")
def home(request):
    _enabled()
    memberships = SchoolMember.objects.filter(user=request.user).select_related("school").order_by("school__name")
    return _page(request, title="Your institutions", memberships=memberships, access_picker=True)


def _school(request, pk):
    if request.user.is_staff and not getattr(request.user, "is_verified", lambda: False)():
        raise PermissionDenied
    school = get_object_or_404(Institution, pk=pk)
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
        access_requests=(
            school.members.filter(active=False, verified_at__isnull=False)
            if school.primary_claimant_id and school.primary_claimant.user_id == request.user.pk
            else ()
        ),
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
        title="Institution billing",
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
        title="Institution invoice",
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
        return redirect("admin:school_portal_institution_changelist")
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


def _registration_mail(member, link, unlisted):
    try:
        send_mail(
            "Verify your Amaris institution email",
            "Verify your institution email: " + link,
            settings.DEFAULT_FROM_EMAIL,
            [member.email],
            fail_silently=False,
            action_url=link,
            action_label="Verify your institution email",
        )
    except Exception:
        pass  # Registration remains pending; do not log mail addresses or tokens.
    if unlisted:
        contacts = get_user_model().objects.filter(is_active=True, is_staff=True, groups__name="Upload alerts")
        emails = sorted(set(contacts.exclude(email="").values_list("email", flat=True)))
        if emails:
            review_url = settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/") + reverse(
                "admin:school_portal_institution_claim",
                args=[member.school_id],
            )
            try:
                send_mail(
                    "Unlisted Amaris institution to verify",
                    "Review the pending institution: " + review_url,
                    settings.DEFAULT_FROM_EMAIL,
                    emails,
                    fail_silently=False,
                    action_url=review_url,
                    action_label="Review in Django Admin",
                )
            except Exception:
                pass


@require_http_methods(["GET"])
def directory_search(request):
    _enabled()
    term = request.GET.get("q", "")
    if len(term.strip()) < 3:
        return JsonResponse({"results": []})
    if not _limit(request, "directory-search", 90):
        return JsonResponse({"results": []}, status=429)
    return JsonResponse({"results": autocomplete(term)})


@require_http_methods(["POST"])
@login_required(login_url="school_portal:login")
def member_request(request):
    _enabled()
    try:
        request_access(request.POST.get("directory_entry", ""), request.user)
    except (DirectoryEntry.DoesNotExist, Institution.DoesNotExist, ValidationError, PermissionDenied) as exc:
        raise Http404 from exc
    return _page(
        request, title="Access requested", detail="The verified institution administrator can approve your request."
    )


@require_http_methods(["POST"])
@login_required(login_url="school_portal:login")
def member_approve(request, pk, member_id):
    _enabled()
    _school(request, pk)
    try:
        grant_member_access(pk, request.user, member_id)
    except (SchoolMember.DoesNotExist, ValidationError, PermissionDenied) as exc:
        raise Http404 from exc
    return redirect("school_portal:dashboard", pk)
