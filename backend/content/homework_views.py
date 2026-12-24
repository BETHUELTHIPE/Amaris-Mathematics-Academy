"""Private, booking-scoped student homework; never publish uploads to the Library."""

from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, HttpResponseRedirect
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import SupabaseStudentAuthentication
from .library_models import validate_library_file
from .models import LiveClassBooking
from .services.direct_uploads import DirectUploadedFile, download_url, form_data, is_direct
from .services.homework_storage import digest, homework_download, read_verified
from .tutor_academic_models import TutorAcademicRecord
from .tutor_views import SupabaseTutorAuthentication


class HomeworkUploadSerializer(serializers.Serializer):
    file = serializers.FileField()

    def validate_file(self, value):
        if not isinstance(value, DirectUploadedFile) and value.size > 10 * 1024 * 1024:
            raise serializers.ValidationError("Homework must be at most 10 MB.")
        try:
            validate_library_file(value)
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return value


class HomeworkStateSerializer(serializers.Serializer):
    assigned = serializers.BooleanField()
    submitted = serializers.BooleanField()
    filename = serializers.CharField(allow_blank=True)
    attendance = serializers.CharField(allow_blank=True)
    score = serializers.IntegerField(allow_null=True)
    homework = serializers.CharField(allow_blank=True)


class HomeworkUnavailable(APIException):
    status_code = 503
    default_detail = "Private homework storage is temporarily unavailable."


class PrivateHomeworkView(APIView):
    permission_classes = (IsAuthenticated,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def booking(self, request, reference, *, lock=False):
        rows = LiveClassBooking.objects.filter(
            reference=reference,
            status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
            gateway_verified_at__isnull=False,
        )
        rows = self.owned(rows, request)
        if lock:
            rows = rows.select_for_update()
        booking = rows.first()
        if booking is None:
            raise NotFound()
        return booking

    @staticmethod
    def state(record):
        return {
            "assigned": bool(record and record.homework in ("assigned", "submitted")),
            "submitted": bool(record and record.homework_file),
            "filename": record.homework_original_name if record and record.homework_file else "",
            "attendance": record.get_attendance_display() if record else "",
            "score": record.score if record else None,
            "homework": record.get_homework_display() if record else "",
        }


class StudentHomeworkView(PrivateHomeworkView):
    authentication_classes = (SupabaseStudentAuthentication,)
    parser_classes = (MultiPartParser,)

    def owned(self, rows, request):
        return rows.filter(student=request.user.student)

    @extend_schema(responses=HomeworkStateSerializer)
    def get(self, request, reference):
        return Response(self.state(getattr(self.booking(request, reference), "academic_record", None)))

    @extend_schema(request=HomeworkUploadSerializer, responses={201: HomeworkStateSerializer})
    def post(self, request, reference):
        self.booking(request, reference)
        owner = f"student:{request.user.student.supabase_user_id}"
        try:
            data = form_data(request, ("file",), purpose="homework", owner=owner)
        except ValidationError as exc:
            raise serializers.ValidationError({"file": exc.messages}) from exc
        serializer = HomeworkUploadSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        upload = serializer.validated_data["file"]
        stored = None
        try:
            with transaction.atomic():
                booking = self.booking(request, reference, lock=True)
                record = TutorAcademicRecord.objects.select_for_update().filter(booking=booking).first()
                if record is None or record.homework not in ("assigned", "submitted"):
                    return Response({"detail": "No homework has been assigned for this booking."}, status=409)
                if record.homework_file:
                    return Response({"detail": "Homework has already been uploaded."}, status=409)
                if isinstance(upload, DirectUploadedFile):
                    # Already in private storage, and checked there.
                    expected = upload.row.sha256
                    record.homework_file.name = upload.claim()
                else:
                    upload.seek(0)
                    expected = digest(upload.read())
                    upload.seek(0)
                    record.homework_file.save(upload.name, upload, save=False)
                    stored = (record.homework_file.storage, record.homework_file.name)
                    read_verified(*stored, expected)
                record.homework_sha256 = expected
                record.homework_primary_at = timezone.now()
                record.homework_original_name = Path(upload.name).name[:255]
                record.homework_submitted_at = timezone.now()
                record.homework = "submitted"
                record.save(
                    update_fields=[
                        "homework_file",
                        "homework_original_name",
                        "homework_submitted_at",
                        "homework",
                        "homework_sha256",
                        "homework_primary_at",
                        "updated_at",
                    ]
                )
            return Response(self.state(record), status=201)
        except Exception as exc:
            if stored:
                try:
                    stored[0].delete(stored[1])
                except (OSError, BotoCoreError, ClientError):
                    pass
            if isinstance(exc, (OSError, BotoCoreError, ClientError)):
                raise HomeworkUnavailable() from exc
            raise


class TutorHomeworkDownloadView(PrivateHomeworkView):
    authentication_classes = (SupabaseTutorAuthentication,)

    def owned(self, rows, request):
        return rows.filter(slot__tutor=request.user)

    @extend_schema(responses={(200, "application/octet-stream"): bytes, 302: None})
    def get(self, request, reference):
        record = getattr(self.booking(request, reference), "academic_record", None)
        if not record or not record.homework_file:
            raise NotFound()
        try:
            if is_direct(record.homework_file.name):
                return HttpResponseRedirect(download_url(record.homework_file.name, record.homework_original_name))
            return FileResponse(
                homework_download(record),
                as_attachment=True,
                filename=record.homework_original_name,
                content_type="application/octet-stream",
            )
        except (OSError, BotoCoreError, ClientError) as exc:
            raise HomeworkUnavailable() from exc
