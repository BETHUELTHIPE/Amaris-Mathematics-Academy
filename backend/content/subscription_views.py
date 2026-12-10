from botocore.exceptions import BotoCoreError, ClientError
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .serializers import ErrorDetailSerializer
from .services.payments import PaymentSecurityError, _payfast_mode
from .services.subscriptions import create_subscription_checkout, request_included_session, subscription_invoice
from .student_views import StudentAPIView
from .subscription_models import CurriculumSubscription, IncludedSessionRequest


class SubscriptionInput(serializers.Serializer):
    curriculum = serializers.ChoiceField(choices=CurriculumSubscription.Curriculum.choices)
    months = serializers.ChoiceField(choices=[4, 8])
    idempotency_key = serializers.RegexField(r"^[A-Za-z0-9_-]{8,64}$")


class SubscriptionOutput(serializers.ModelSerializer):
    curriculum_label = serializers.CharField(source="get_curriculum_display")
    active = serializers.SerializerMethodField()

    class Meta:
        model = CurriculumSubscription
        fields = (
            "reference", "curriculum", "curriculum_label", "months", "amount", "currency",
            "status", "gateway_mode", "checkout_expires_at", "starts_at", "ends_at", "active",
        )

    def get_active(self, obj) -> bool:
        return bool(
            obj.status == obj.Status.PAID and obj.gateway_verified_at and obj.gateway_mode == "sandbox"
            and _payfast_mode() == "sandbox" and obj.starts_at and obj.ends_at
            and obj.starts_at <= timezone.now() < obj.ends_at
        )


class SubscriptionCheckoutOutput(serializers.Serializer):
    subscription = SubscriptionOutput()
    gateway_url = serializers.URLField()
    fields = serializers.DictField(child=serializers.CharField())


class SessionInput(serializers.Serializer):
    preferred_start = serializers.DateTimeField()


class SessionOutput(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    duration_minutes = serializers.SerializerMethodField()

    class Meta:
        model = IncludedSessionRequest
        fields = ("id", "preferred_start", "week_start", "ordinal", "status", "duration_minutes")

    def get_status(self, obj) -> str:
        return "requested"

    def get_duration_minutes(self, obj) -> int:
        return 120


class SubscriptionWriteThrottle(UserRateThrottle):
    scope = "subscription_write"
    rate = "24/hour"


class SubscriptionListView(StudentAPIView):
    @extend_schema(responses={200: SubscriptionOutput(many=True)})
    def get(self, request):
        return Response(SubscriptionOutput(CurriculumSubscription.objects.filter(student=self.student)[:100], many=True).data)


class SubscriptionCheckoutView(StudentAPIView):
    throttle_classes = (SubscriptionWriteThrottle,)

    @extend_schema(request=SubscriptionInput, responses={201: SubscriptionCheckoutOutput, 409: ErrorDetailSerializer})
    def post(self, request):
        data = SubscriptionInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            item, url, fields = create_subscription_checkout(student=self.student, **data.validated_data)
        except PaymentSecurityError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response({"subscription": SubscriptionOutput(item).data, "gateway_url": url, "fields": fields}, status=201)


class SubscriptionStatusView(StudentAPIView):
    @extend_schema(responses={200: SubscriptionOutput, 404: ErrorDetailSerializer})
    def get(self, request, reference):
        item = get_object_or_404(CurriculumSubscription, student=self.student, reference=reference)
        return Response(SubscriptionOutput(item).data)


class SubscriptionInvoiceView(StudentAPIView):
    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 409: ErrorDetailSerializer})
    def get(self, request, reference):
        item = get_object_or_404(CurriculumSubscription, student=self.student, reference=reference)
        try:
            document = subscription_invoice(item)
        except PaymentSecurityError as exc:
            return Response({"detail": str(exc)}, status=409)
        except (OSError, BotoCoreError, ClientError):
            return Response({"detail": "Invoice temporarily unavailable."}, status=503)
        return FileResponse(document, as_attachment=True, filename=f"INV-{item.reference}.pdf")


class IncludedSessionRequestView(StudentAPIView):
    throttle_classes = (SubscriptionWriteThrottle,)

    def subscription(self, reference):
        return get_object_or_404(CurriculumSubscription, student=self.student, reference=reference)

    @extend_schema(responses={200: SessionOutput(many=True)})
    def get(self, request, reference):
        rows = self.subscription(reference).session_requests.order_by("-preferred_start")[:100]
        return Response(SessionOutput(rows, many=True).data)

    @extend_schema(request=SessionInput, responses={200: SessionOutput, 201: SessionOutput, 409: ErrorDetailSerializer})
    def post(self, request, reference):
        subscription = self.subscription(reference)
        data = SessionInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            row, created = request_included_session(subscription, **data.validated_data)
        except PaymentSecurityError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response(SessionOutput(row).data, status=201 if created else 200)
