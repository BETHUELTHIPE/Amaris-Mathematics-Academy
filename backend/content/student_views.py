from __future__ import annotations

from botocore.exceptions import BotoCoreError, ClientError
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import SupabaseStudentAuthentication
from .models import (
    Course,
    CourseCategory,
    CourseModule,
    Enrollment,
    Lesson,
    LiveClassBooking,
    Payment,
    VideoRequest,
)
from .payment_models import Invoice, NotificationOutbox
from .serializers import (
    AcceptancePaymentCompleteResponseSerializer,
    AcceptanceSeedResponseSerializer,
    CheckoutResponseSerializer,
    PaymentConflictResponseSerializer,
    PaymentStatusResponseSerializer,
    ResumeSerializer,
    StudentCourseEnrollmentSerializer,
    StudentLessonResponseSerializer,
)
from .services.course_media import lesson_playback_url
from .services.invoices import InvoiceArchiveError, archive_invoice_pdf, invoice_storage_path
from .services.payments import (
    CourseCheckoutConflict,
    PaymentSecurityError,
    _payfast_mode,
    create_checkout,
    process_payfast_notification,
)
from .services.subscriptions import active_course_access


class CheckoutRequestSerializer(serializers.Serializer):
    course_slug = serializers.SlugField(max_length=200)
    idempotency_key = serializers.RegexField(r"^[A-Za-z0-9_-]{8,64}$")


class ProgressRequestSerializer(serializers.Serializer):
    course_slug = serializers.SlugField(max_length=200)
    lesson_slug = serializers.SlugField(max_length=200)
    position_seconds = serializers.IntegerField(min_value=0, max_value=24 * 60 * 60)
    progress_percent = serializers.IntegerField(min_value=0, max_value=100, required=False)


class StudentOrderSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("course", "live_class", "video_request"))
    reference = serializers.CharField()
    title = serializers.CharField()
    detail = serializers.CharField()
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    currency = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    created_at = serializers.DateTimeField()
    paid_at = serializers.DateTimeField(allow_null=True)
    invoice_number = serializers.CharField(allow_blank=True, allow_null=True)
    invoice_ready = serializers.BooleanField()
    href = serializers.CharField()


class StudentNotificationSerializer(serializers.Serializer):
    id = serializers.CharField()
    category = serializers.ChoiceField(choices=("payment", "live_class", "video_request"))
    title = serializers.CharField()
    message = serializers.CharField()
    delivery_status = serializers.CharField()
    occurred_at = serializers.DateTimeField()
    href = serializers.CharField()


class StudentAPIView(APIView):
    authentication_classes = (SupabaseStudentAuthentication,)
    permission_classes = (IsAuthenticated,)

    @property
    def student(self):
        return self.request.user.student

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


def _paid_enrollments(student):
    verified_purchase = Payment.objects.filter(
        student_id=OuterRef("student_id"),
        course_id=OuterRef("course_id"),
        status=Payment.Status.PAID,
        gateway_verified_at__isnull=False,
        amount__gt=0,
    )
    return Enrollment.objects.filter(
        Q(Exists(verified_purchase)) | active_course_access(student, 'course__'),
        student=student,
        status__in=(Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED),
    )


def _enrollment_for_access(student, course_slug, *, write=False):
    existing = _paid_enrollments(student).select_related("course", "last_lesson", "last_lesson__module")
    if write:
        # Lock only Enrollment; related last-lesson records are nullable.
        existing = existing.select_for_update(of=("self",))
    row = existing.filter(course__slug=course_slug).first()
    if row:
        return row
    course = get_object_or_404(Course.objects.filter(active_course_access(student)), slug=course_slug)
    prior = Enrollment.objects.filter(student=student, course=course)
    if write:
        # Student-level serialization is shared with settlement and booking requests.
        from .models import StudentRecord

        StudentRecord.objects.select_for_update().get(pk=student.pk)
        course = get_object_or_404(Course.objects.filter(active_course_access(student)), pk=course.pk)
        row, _ = prior.select_for_update().get_or_create(
            student=student, course=course,
            defaults={"status": Enrollment.Status.ACTIVE, "subscription_progress": True}
        )
        if row.status != Enrollment.Status.ACTIVE and row.status != Enrollment.Status.COMPLETED:
            raise Http404()
        return row
    if prior.exists():
        raise Http404()
    return Enrollment(student=student, course=course, status=Enrollment.Status.ACTIVE, subscription_progress=True)


class StudentCoursesView(StudentAPIView):
    @extend_schema(responses=StudentCourseEnrollmentSerializer(many=True))
    def get(self, request):
        first_lesson = Lesson.objects.filter(
            Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
            module__is_published=True,
            is_published=True,
        ).order_by("module__order", "order", "id")
        enrollments = (
            _paid_enrollments(self.student)
            .select_related("course", "last_lesson", "last_lesson__module")
            .annotate(first_lesson_slug=Subquery(
                first_lesson.filter(module__course_id=OuterRef("course_id")).values("slug")[:1]
            ))
            .order_by("-enrolled_at")
        )
        rows = [
            {
                "course": {
                    "slug": enrollment.course.slug, "title": enrollment.course.title,
                    "first_lesson_slug": enrollment.first_lesson_slug or "",
                },
                "resume": _resume_payload(enrollment),
            }
            for enrollment in enrollments
        ]
        # Derive eligible courses without writing enrollment rows on a dashboard GET.
        included = (
            Course.objects.filter(active_course_access(self.student))
            .exclude(enrollments__student=self.student)
            .annotate(first_lesson_slug=Subquery(
                first_lesson.filter(module__course_id=OuterRef("pk")).values("slug")[:1]
            ))
            .order_by("title", "pk")[:100]
        )
        for course in included:
            rows.append({
                "course": {"slug": course.slug, "title": course.title, "first_lesson_slug": course.first_lesson_slug or ""},
                "resume": _resume_payload(Enrollment(
                    student=self.student, course=course, status=Enrollment.Status.ACTIVE, subscription_progress=True
                )),
            })
        return Response(rows)


class StudentOrdersView(StudentAPIView):
    @extend_schema(responses=StudentOrderSerializer(many=True))
    def get(self, request):
        student = request.user.student
        orders = []

        payments = (
            Payment.objects.filter(student=student).select_related("course", "invoice").only(
                "reference", "amount", "currency", "status", "created_at", "paid_at", "gateway_verified_at",
                "course__title", "course__slug", "invoice__invoice_number",
            )[:100]
        )
        for payment in payments:
            try:
                invoice = payment.invoice
            except Invoice.DoesNotExist:
                invoice = None
            orders.append(
                {
                    "kind": "course",
                    "reference": payment.reference,
                    "title": payment.course.title,
                    "detail": "Course enrolment",
                    "amount": payment.amount,
                    "currency": payment.currency,
                    "status": payment.status,
                    "status_label": payment.get_status_display(),
                    "created_at": payment.created_at,
                    "paid_at": payment.paid_at,
                    "invoice_number": invoice.invoice_number if invoice else None,
                    "invoice_ready": bool(
                        invoice and payment.status == Payment.Status.PAID and payment.gateway_verified_at
                    ),
                    "href": f"/courses/{payment.course.slug}",
                }
            )

        bookings = (
            LiveClassBooking.objects.filter(student=student).select_related("slot__tutor").only(
                "reference", "topic", "amount", "currency", "status", "created_at", "paid_at",
                "invoice_number", "confirmation_sent_at",
                "slot__tutor__first_name", "slot__tutor__last_name", "slot__tutor__username",
            )[:100]
        )
        for booking in bookings:
            orders.append(
                {
                    "kind": "live_class",
                    "reference": booking.reference,
                    "title": booking.topic,
                    "detail": f"Online live class with {booking.slot.tutor_display_name}",
                    "amount": booking.amount,
                    "currency": booking.currency,
                    "status": booking.status,
                    "status_label": booking.get_status_display(),
                    "created_at": booking.created_at,
                    "paid_at": booking.paid_at,
                    "invoice_number": booking.invoice_number,
                    "invoice_ready": bool(booking.invoice_number and booking.confirmation_sent_at),
                    "href": f"/book-online-live-class/confirmation?reference={booking.reference}",
                }
            )

        video_requests = VideoRequest.objects.filter(student=student).only(
            "reference", "topic", "request_type", "amount", "currency", "status", "created_at", "paid_at",
            "invoice_number", "confirmation_sent_at",
        )[:100]
        for item in video_requests:
            orders.append(
                {
                    "kind": "video_request",
                    "reference": item.reference,
                    "title": item.topic,
                    "detail": item.get_request_type_display(),
                    "amount": item.amount,
                    "currency": item.currency,
                    "status": item.status,
                    "status_label": item.get_status_display(),
                    "created_at": item.created_at,
                    "paid_at": item.paid_at,
                    "invoice_number": item.invoice_number,
                    "invoice_ready": bool(item.invoice_number and item.confirmation_sent_at),
                    "href": f"/request-a-video/confirmation?reference={item.reference}",
                }
            )

        orders.sort(key=lambda item: item["created_at"], reverse=True)
        return Response(orders[:100])


class StudentNotificationsView(StudentAPIView):
    @extend_schema(responses=StudentNotificationSerializer(many=True))
    def get(self, request):
        student = request.user.student
        notifications = []

        payment_notifications = (
            NotificationOutbox.objects.filter(payment__student=student)
            .select_related("payment__course")
            .only("status", "updated_at", "payment__status", "payment__course__title")
            .order_by("-updated_at")[:100]
        )
        for item in payment_notifications:
            notifications.append(
                {
                    "id": f"payment-{item.pk}",
                    "category": "payment",
                    "title": "Payment confirmation",
                    "message": f"{item.payment.course.title}: {item.payment.get_status_display()}.",
                    "delivery_status": item.get_status_display(),
                    "occurred_at": item.updated_at,
                    "href": "/dashboard/orders",
                }
            )

        booking_events = LiveClassBooking.objects.filter(student=student).select_related("slot__tutor").only(
            "reference", "topic", "confirmation_sent_at", "reminder_sent_at",
            "slot__tutor__first_name", "slot__tutor__last_name", "slot__tutor__username",
        )[:100]
        for booking in booking_events:
            if booking.confirmation_sent_at:
                notifications.append(
                    {
                        "id": f"live-confirmed-{booking.pk}",
                        "category": "live_class",
                        "title": "Live class confirmed",
                        "message": f"{booking.topic} with {booking.slot.tutor_display_name} is confirmed.",
                        "delivery_status": "Sent",
                        "occurred_at": booking.confirmation_sent_at,
                        "href": f"/book-online-live-class/confirmation?reference={booking.reference}",
                    }
                )
            if booking.reminder_sent_at:
                notifications.append(
                    {
                        "id": f"live-reminder-{booking.pk}",
                        "category": "live_class",
                        "title": "Live class reminder",
                        "message": f"Your class on {booking.topic} starts soon.",
                        "delivery_status": "Sent",
                        "occurred_at": booking.reminder_sent_at,
                        "href": f"/book-online-live-class/confirmation?reference={booking.reference}",
                    }
                )

        video_events = (
            ("confirmation_sent_at", "Video request queued", "Your paid video request entered the tutor queue."),
            ("position_one_sent_at", "Your video request is next", "Your request has reached the front of the queue."),
            ("recording_sent_at", "Video recording started", "A tutor has started preparing your explanation."),
            (
                "ready_notification_sent_at",
                "Your requested video is ready",
                "Your private explanation is ready to watch.",
            ),
        )
        video_rows = VideoRequest.objects.filter(student=student).only(
            "reference", "topic", *(field for field, _title, _message in video_events)
        )[:100]
        for item in video_rows:
            for field, title, message in video_events:
                occurred_at = getattr(item, field)
                if occurred_at:
                    notifications.append(
                        {
                            "id": f"video-{field}-{item.pk}",
                            "category": "video_request",
                            "title": title,
                            "message": f"{item.topic}: {message}",
                            "delivery_status": "Sent",
                            "occurred_at": occurred_at,
                            "href": f"/request-a-video/confirmation?reference={item.reference}",
                        }
                    )

        notifications.sort(key=lambda item: item["occurred_at"], reverse=True)
        return Response(notifications[:100])


class StudentCourseInvoiceDownloadView(StudentAPIView):
    @extend_schema(
        responses={
            (200, "application/pdf"): OpenApiTypes.BINARY,
            404: OpenApiResponse(description="Invoice not found for this student."),
            503: OpenApiResponse(description="Invoice storage is temporarily unavailable."),
        }
    )
    def get(self, request, reference: str):
        invoice = (
            Invoice.objects.select_related("payment", "student", "course")
            .filter(
                payment__reference=reference,
                payment__student=request.user.student,
                student=request.user.student,
                payment__status=Payment.Status.PAID,
                payment__gateway_verified_at__isnull=False,
            )
            .first()
        )
        if invoice is None:
            return Response({"detail": "Invoice not found."}, status=status.HTTP_404_NOT_FOUND)

        storage = storages["student_private"]
        path = invoice_storage_path(invoice)
        try:
            if not storage.exists(path):
                archive_invoice_pdf(invoice, storage=storage)
            document = storage.open(path, "rb")
        except (OSError, ValueError, BotoCoreError, ClientError, InvoiceArchiveError):
            return Response(
                {"detail": "Invoice is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        response = FileResponse(document, as_attachment=True, filename=f"{invoice.invoice_number}.pdf")
        response["Cache-Control"] = "private, no-store"
        return response


class StudentLessonView(StudentAPIView):
    @extend_schema(responses=StudentLessonResponseSerializer)
    def get(self, request, course_slug: str, lesson_slug: str):
        enrollment = _enrollment_for_access(self.student, course_slug)
        lesson = get_object_or_404(
            Lesson.objects.select_related("module", "video"),
            Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
            module__course=enrollment.course,
            module__is_published=True,
            slug=lesson_slug,
            is_published=True,
        )
        video = lesson.video
        return Response(
            {
                "course_slug": enrollment.course.slug,
                "course_title": enrollment.course.title,
                "lesson": {
                    "id": lesson.pk,
                    "slug": lesson.slug,
                    "title": lesson.title,
                    "summary": lesson.summary,
                    "lesson_body": lesson.lesson_body,
                    "duration_minutes": lesson.duration_minutes,
                    "module": lesson.module.title,
                    "video": (
                        {
                            "provider": video.provider,
                            "youtube_video_id": (
                                video.youtube_video_id if video.provider == video.Provider.YOUTUBE else ""
                            ),
                            "duration_seconds": video.duration_seconds,
                            "playback_url": lesson_playback_url(video),
                        }
                        if video and video.is_live
                        else None
                    ),
                },
                "resume": _resume_payload(enrollment),
            }
        )


class AcceptanceSeedView(StudentAPIView):
    """Create deterministic synthetic staging data for protected release checks only."""

    @extend_schema(request=None, responses={200: AcceptanceSeedResponseSerializer})
    def post(self, request):
        auth = request.auth if isinstance(request.auth, dict) else {}
        if auth.get("provider") != "github-actions-oidc":
            raise PermissionDenied("Synthetic acceptance seeding is restricted to GitHub Actions OIDC.")

        category, _ = CourseCategory.objects.get_or_create(
            slug="acceptance-testing",
            defaults={
                "name": "Acceptance Testing",
                "description": "Synthetic release-acceptance fixtures only.",
                "is_active": True,
            },
        )
        course, _ = Course.objects.update_or_create(
            slug="acceptance-capacity-mathematics",
            defaults={
                "category": category,
                "title": "Synthetic Acceptance Mathematics",
                "short_description": "Synthetic release-acceptance course.",
                "description": "No real student, payment, or academic data is used.",
                "curriculum": "Synthetic",
                "academic_level": "Acceptance",
                "price": "1.00",
                "status": Course.Status.PUBLISHED,
                "featured": False,
            },
        )
        module, _ = CourseModule.objects.update_or_create(
            course=course,
            order=1,
            defaults={
                "title": "Acceptance Algebra",
                "description": "Synthetic module.",
                "is_published": True,
            },
        )
        lesson, _ = Lesson.objects.update_or_create(
            module=module,
            order=1,
            defaults={
                "slug": "acceptance-algebra",
                "title": "Acceptance Algebra",
                "summary": "Synthetic lesson used only for release verification.",
                "lesson_body": "Synthetic lesson content. No real student data.",
                "duration_minutes": 20,
                "is_published": True,
                "is_free_preview": False,
            },
        )
        enrollment, _ = Enrollment.objects.get_or_create(
            student=request.user.student,
            course=course,
        )

        Payment.objects.filter(
            student=request.user.student,
            course=course,
            status=Payment.Status.PENDING,
            reference__startswith="PF-acceptance-",
        ).delete()

        return Response(
            {
                "student": "synthetic",
                "course_slug": course.slug,
                "lesson_slug": lesson.slug,
                "enrollment_status": enrollment.status,
            }
        )


class _AcceptancePayFastGateway:
    def verify_notification(self, payload):
        del payload
        return True


class AcceptancePaymentCompleteView(StudentAPIView):
    """Complete one synthetic staging payment through the real fulfillment path."""

    @extend_schema(
        request=None,
        responses={200: AcceptancePaymentCompleteResponseSerializer, 409: PaymentConflictResponseSerializer},
    )
    def post(self, request, reference: str):
        auth = request.auth if isinstance(request.auth, dict) else {}
        if auth.get("provider") != "github-actions-oidc":
            raise PermissionDenied("Synthetic acceptance payment completion is restricted to GitHub Actions OIDC.")
        try:
            sandbox = _payfast_mode() == "sandbox"
        except PaymentSecurityError:
            sandbox = False
        if not sandbox:
            raise PermissionDenied("Synthetic acceptance payment completion requires PayFast sandbox mode.")
        if not reference.startswith("PF-acceptance-"):
            raise PermissionDenied("Only synthetic acceptance payments can be completed.")

        payment = get_object_or_404(
            Payment.objects.select_related("student", "course"),
            reference=reference,
            student=request.user.student,
            course__slug="acceptance-capacity-mathematics",
        )
        payload = {
            "m_payment_id": payment.reference,
            "pf_payment_id": f"ACCEPTANCE-{payment.reference[-32:]}",
            "payment_status": "COMPLETE",
            "amount_gross": f"{payment.amount:.2f}",
            "custom_str1": str(payment.student.supabase_user_id),
            "custom_str2": payment.course.slug,
            "signature": "synthetic-acceptance-never-sent",
        }
        result = process_payfast_notification(payload, gateway=_AcceptancePayFastGateway())
        if not result.accepted:
            return Response(
                {"status": result.payment_status, "reason": result.reason},
                status=status.HTTP_409_CONFLICT,
            )

        payment.refresh_from_db()
        return Response(
            {
                "payment_reference": payment.reference,
                "status": payment.status,
                "enrollment_status": payment.enrollment.status if payment.enrollment_id else None,
            }
        )


class CheckoutConflictSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=("already_paid", "payment_pending", "attempt_closed"))
    detail = serializers.CharField()
    payment_reference = serializers.CharField()


class CheckoutView(StudentAPIView):
    @extend_schema(request=CheckoutRequestSerializer,
                   responses={201: CheckoutResponseSerializer, 409: CheckoutConflictSerializer})
    def post(self, request):
        serializer = CheckoutRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        course = get_object_or_404(
            Course,
            slug=values["course_slug"],
            status=Course.Status.PUBLISHED,
            is_published=True,
        )
        try:
            checkout = create_checkout(
                student=request.user.student,
                course=course,
                idempotency_key=values["idempotency_key"],
            )
        except CourseCheckoutConflict as exc:
            return Response(
                {"code": exc.code, "detail": str(exc), "payment_reference": exc.reference},
                status=status.HTTP_409_CONFLICT,
            )
        except PaymentSecurityError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc

        payment = Payment.objects.get(reference=checkout.payment_reference, student=request.user.student)
        if payment.status != Payment.Status.PENDING or payment.provider_reference:
            code = ("already_paid" if payment.status == Payment.Status.PAID and payment.paid_at
                    and payment.gateway_verified_at else "payment_pending")
            return Response(
                {"code": code, "detail": "Check your orders before trying again.", "payment_reference": payment.reference},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(
            {
                "payment_reference": checkout.payment_reference,
                "status": payment.status,
                "gateway_url": checkout.gateway_url,
                "fields": checkout.fields,
                "course": {"slug": course.slug, "title": course.title},
            },
            status=status.HTTP_201_CREATED,
        )


class PaymentStatusView(StudentAPIView):
    @extend_schema(responses=PaymentStatusResponseSerializer)
    def get(self, request, reference: str):
        payment = get_object_or_404(
            Payment.objects.select_related("enrollment", "course"),
            reference=reference,
            student=request.user.student,
        )
        return Response(
            {
                "payment_reference": payment.reference,
                "status": payment.status,
                "course_slug": payment.course.slug,
                "paid_at": payment.paid_at,
                "enrollment_status": payment.enrollment.status if payment.enrollment_id else None,
            }
        )


class ProgressView(StudentAPIView):
    @extend_schema(request=ProgressRequestSerializer, responses=ResumeSerializer)
    def patch(self, request):
        serializer = ProgressRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data

        with transaction.atomic():
            enrollment = _enrollment_for_access(self.student, values["course_slug"], write=True)
            lesson = get_object_or_404(
                Lesson.objects.select_related("module"),
                Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
                module__course=enrollment.course,
                slug=values["lesson_slug"],
                is_published=True,
                module__is_published=True,
            )
            enrollment.last_lesson = lesson
            enrollment.last_position_seconds = values["position_seconds"]
            enrollment.progress_updated_at = timezone.now()
            update_fields = ["last_lesson", "last_position_seconds", "progress_updated_at", "updated_at"]
            if "progress_percent" in values:
                enrollment.progress_percent = max(enrollment.progress_percent, values["progress_percent"])
                update_fields.append("progress_percent")
            enrollment.save(update_fields=update_fields)

        return Response(_resume_payload(enrollment))


class ResumeView(StudentAPIView):
    @extend_schema(responses=ResumeSerializer)
    def get(self, request, course_slug: str):
        enrollment = _enrollment_for_access(self.student, course_slug)
        return Response(_resume_payload(enrollment))


def _resume_payload(enrollment: Enrollment) -> dict:
    lesson = enrollment.last_lesson
    return {
        "course_slug": enrollment.course.slug,
        "enrollment_status": enrollment.status,
        "progress_percent": enrollment.progress_percent,
        "last_position_seconds": enrollment.last_position_seconds,
        "last_lesson": (
            {
                "id": lesson.pk,
                "slug": lesson.slug,
                "title": lesson.title,
                "module": lesson.module.title,
            }
            if lesson
            else None
        ),
        "progress_updated_at": enrollment.progress_updated_at,
    }
