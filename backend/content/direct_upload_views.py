"""Start, sign and finish browser-to-S3 uploads for signed-in people."""

import json

from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import SupabaseStudentAuthentication
from .direct_upload_models import DirectUpload
from .services import direct_uploads
from .tutor_application_views import ApplicantAuthentication
from .tutor_views import SupabaseTutorAuthentication

AUTHENTICATION = {
    "video-request": SupabaseStudentAuthentication,
    "homework": SupabaseStudentAuthentication,
    "library": SupabaseTutorAuthentication,
    "tutor-application": ApplicantAuthentication,
}
ADMIN_PERMISSIONS = {
    "admin-library": ("content.add_libraryresource", "content.change_libraryresource"),
    "admin-resource": ("content.add_resourceasset", "content.change_resourceasset"),
    "admin-announcement": (),
}


def upload_owner(purpose, user):
    if AUTHENTICATION[purpose] is SupabaseStudentAuthentication:
        return f"student:{user.student.supabase_user_id}"
    return f"{'tutor' if purpose == 'library' else 'applicant'}:{user.pk}"


class BeginInput(serializers.Serializer):
    filename = serializers.CharField(max_length=1000)
    size = serializers.IntegerField(min_value=1)


class DirectUploadUnavailable(APIException):
    status_code = 503
    default_detail = "Large uploads are temporarily unavailable. Please try again later."


@extend_schema(exclude=True)
class PrivateUploadView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)

    def get_authenticators(self):
        authentication = AUTHENTICATION.get(self.kwargs.get("purpose", ""))
        return [authentication()] if authentication else []

    def initial(self, request, *args, **kwargs):
        if kwargs["purpose"] not in AUTHENTICATION:
            raise Http404
        super().initial(request, *args, **kwargs)
        if not direct_uploads.enabled():
            raise DirectUploadUnavailable()

    def handle_exception(self, exc):
        if isinstance(exc, DjangoValidationError):
            exc = ValidationError({"detail": exc.messages[0]})
        elif isinstance(exc, OSError):
            exc = DirectUploadUnavailable()
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def row(self, purpose, upload_id):
        return get_object_or_404(
            DirectUpload, pk=upload_id, purpose=purpose, owner=upload_owner(purpose, self.request.user)
        )


@extend_schema(exclude=True)
class DirectUploadView(PrivateUploadView):
    def post(self, request, purpose):
        form = BeginInput(data=request.data)
        form.is_valid(raise_exception=True)
        row = direct_uploads.begin(owner=upload_owner(purpose, request.user), purpose=purpose, **form.validated_data)
        return Response(begun(row), status=201)


@extend_schema(exclude=True)
class DirectUploadPartsView(PrivateUploadView):
    def get(self, request, purpose, upload_id, first):
        return Response({"urls": direct_uploads.part_urls(self.row(purpose, upload_id), first)})


@extend_schema(exclude=True)
class DirectUploadFinishView(PrivateUploadView):
    def post(self, request, purpose, upload_id):
        return Response({"id": str(direct_uploads.finish(self.row(purpose, upload_id)).pk)})


def begun(row):
    return {"id": str(row.pk), "part_size": direct_uploads.PART_BYTES, "parts": direct_uploads.part_count(row)}


@require_POST
@user_passes_test(lambda user: user.is_active and user.is_staff, login_url="admin:login")
def admin_direct_upload(request):
    """The same three steps for admin pages, in one CSRF-protected address."""
    try:
        data = json.loads(request.body[:4096])
        purpose, step = data["purpose"], data["step"]
        needed = ADMIN_PERMISSIONS[purpose]
    except (KeyError, TypeError, ValueError):
        return JsonResponse({"detail": "Invalid upload details."}, status=400)
    if not (any(request.user.has_perm(name) for name in needed) if needed else request.user.is_superuser):
        raise PermissionDenied
    if not direct_uploads.enabled():
        return JsonResponse({"detail": DirectUploadUnavailable.default_detail}, status=503)
    owner = f"admin:{request.user.pk}"
    try:
        if step == "begin":
            form = BeginInput(data=data)
            form.is_valid(raise_exception=True)
            return JsonResponse(begun(direct_uploads.begin(owner=owner, purpose=purpose, **form.validated_data)))
        row = DirectUpload.objects.filter(pk=data.get("id"), purpose=purpose, owner=owner).first()
        if row is None:
            return JsonResponse({"detail": "This upload has ended. Choose the file again."}, status=404)
        if step == "parts":
            return JsonResponse({"urls": direct_uploads.part_urls(row, int(data["first"]))})
        if step == "finish":
            return JsonResponse({"id": str(direct_uploads.finish(row).pk)})
        return JsonResponse({"detail": "Invalid upload details."}, status=400)
    except DjangoValidationError as exc:
        return JsonResponse({"detail": exc.messages[0]}, status=400)
    except (KeyError, TypeError, ValueError, ValidationError):
        return JsonResponse({"detail": "Invalid upload details."}, status=400)
    except OSError:
        return JsonResponse({"detail": DirectUploadUnavailable.default_detail}, status=503)
