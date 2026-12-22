from django.core.files.base import ContentFile
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_serializer
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from .services.homework_storage import digest
from .services.tutor_personnel import agreement_version, complete_record
from .tutor_personnel_models import TutorPersonnelRecord as Record
from .tutor_views import TutorOnlyAPIView


class PrivatePersonnelView(TutorOnlyAPIView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization"
        response["X-Content-Type-Options"] = "nosniff"
        return response


@extend_schema_serializer(component_name="TutorPersonnelRecord")
class Output(serializers.ModelSerializer):
    version = serializers.SerializerMethodField()
    reference = serializers.SerializerMethodField()

    class Meta:
        model = Record
        fields = (
            "id",
            "reference",
            "kind",
            "status",
            "body",
            "version",
            "start_date",
            "end_date",
            "submitted_at",
            "primary_at",
            "backup_at",
            "emailed_at",
            "reviewed_at",
        )

    def get_version(self, obj) -> str | None:
        return agreement_version(obj) if obj.kind == Record.Kind.CONTRACT else None

    def get_reference(self, obj) -> str:
        return str(obj)


class Signature(serializers.Serializer):
    signed_name = serializers.CharField(min_length=2, max_length=160)
    consent = serializers.BooleanField()

    def validate_consent(self, value):
        if not value:
            raise serializers.ValidationError("Explicit confirmation is required.")
        return value


@extend_schema_serializer(component_name="TutorPersonnelRequest")
class RequestInput(Signature):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=[Record.Kind.LEAVE, Record.Kind.RESIGNATION])
    body = serializers.CharField(min_length=5, max_length=2000)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True)

    def validate(self, attrs):
        if attrs["start_date"] < timezone.localdate():
            raise serializers.ValidationError("Choose a current or future effective date.")
        end = attrs.get("end_date")
        if attrs["kind"] == Record.Kind.LEAVE and (not end or end < attrs["start_date"]):
            raise serializers.ValidationError("Leave requires a valid start and end date.")
        if attrs["kind"] == Record.Kind.RESIGNATION and end:
            raise serializers.ValidationError("Resignation requires only an effective date.")
        return attrs


@extend_schema_serializer(component_name="TutorContractAcceptance")
class AcceptInput(Signature):
    version = serializers.RegexField(r"^[a-f0-9]{64}$")


class TutorPersonnelListView(PrivatePersonnelView):
    @extend_schema(responses=Output(many=True))
    def get(self, request):
        rows = Record.objects.filter(tutor=request.user).defer("pdf")
        return Response(
            Output(
                [*rows.filter(status=Record.Status.OFFERED)[:50], *rows.exclude(status=Record.Status.OFFERED)[:50]],
                many=True,
            ).data
        )

    @extend_schema(request=RequestInput, responses={200: Output, 201: Output})
    def post(self, request):
        form = RequestInput(data=request.data)
        form.is_valid(raise_exception=True)
        values = dict(form.validated_data)
        signed_name = values.pop("signed_name")
        values.pop("consent")
        identifier = values.pop("id")
        with transaction.atomic():
            record, created = Record.objects.get_or_create(
                pk=identifier, defaults={**values, "tutor": request.user, "status": Record.Status.SUBMITTED}
            )
            if record.tutor_id != request.user.pk:
                raise NotFound()
            if not created:
                if (
                    record.kind != values["kind"]
                    or record.body != values["body"]
                    or record.start_date != values["start_date"]
                    or record.end_date != values.get("end_date")
                    or record.signed_name != signed_name
                ):
                    return Response({"detail": "This submission reference is already in use."}, status=409)
                return Response(Output(record).data)
            complete_record(record, signed_name)
        return Response(Output(record).data, status=201)


class TutorContractAcceptView(PrivatePersonnelView):
    @extend_schema(request=AcceptInput, responses=Output)
    def post(self, request, record_id):
        form = AcceptInput(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            record = get_object_or_404(
                Record.objects.select_for_update(), pk=record_id, tutor=request.user, kind=Record.Kind.CONTRACT
            )
            if form.validated_data["version"] != agreement_version(record):
                return Response({"detail": "The agreement has changed. Review it again."}, status=409)
            if record.status == Record.Status.ACCEPTED:
                return Response(Output(record).data)
            if record.status != Record.Status.OFFERED or not record.issued_by_id:
                return Response({"detail": "Agreement not available."}, status=409)
            record.status = Record.Status.ACCEPTED
            complete_record(record, form.validated_data["signed_name"])
        return Response(Output(record).data)


class TutorPersonnelDownloadView(PrivatePersonnelView):
    @extend_schema(responses={(200, "application/pdf"): bytes})
    def get(self, request, record_id):
        record = get_object_or_404(Record, pk=record_id, tutor=request.user, submitted_at__isnull=False)
        data = bytes(record.pdf or b"")
        if not data or digest(data) != record.sha256:
            return Response({"detail": "Document temporarily unavailable."}, status=503)
        return FileResponse(
            ContentFile(data), content_type="application/pdf", as_attachment=True, filename=f"{record}.pdf"
        )
