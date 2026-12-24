"""Student browsing and approved tutor uploads with no public storage URLs."""

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from . import tutor_textbook_archive
from .authentication import SupabaseStudentAuthentication
from .library_models import LibraryResource, validate_library_file
from .models import TutorTeachingScope
from .services.direct_uploads import form_data
from .student_curriculum import CURRICULUM_CHOICES, matching_documents, valid_scope
from .tutor_views import SupabaseTutorAuthentication


class LibraryWriteSerializer(serializers.ModelSerializer):
    is_published = serializers.BooleanField(default=True)
    curriculum = serializers.ChoiceField(choices=CURRICULUM_CHOICES)

    class Meta:
        model = LibraryResource
        fields = (
            "title",
            "description",
            "resource_type",
            "subject",
            "curriculum",
            "level",
            "file",
            "sharing_permitted",
            "is_published",
        )

    def validate_file(self, value):
        try:
            validate_library_file(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return value

    def validate_sharing_permitted(self, value):
        if not value:
            raise serializers.ValidationError("Confirm permission to share this document with students.")
        return value

    def validate(self, attrs):
        if not attrs.get("sharing_permitted"):
            raise serializers.ValidationError({"sharing_permitted": "Confirm permission to share this document."})
        if not valid_scope(attrs["curriculum"], attrs["level"]):
            raise serializers.ValidationError({"level": "Select a level for this curriculum."})
        return attrs


class LibraryReadSerializer(serializers.ModelSerializer):
    can_manage = serializers.SerializerMethodField()

    class Meta:
        model = LibraryResource
        fields = (
            "id",
            "title",
            "description",
            "resource_type",
            "subject",
            "curriculum",
            "level",
            "original_name",
            "size_bytes",
            "content_type",
            "is_published",
            "created_at",
            "can_manage",
        )

    def get_can_manage(self, obj) -> bool:
        return self.context.get("tutor_id") == obj.uploaded_by_id and obj.uploaded_by_id is not None


class LibraryListResponseSerializer(serializers.Serializer):
    results = LibraryReadSerializer(many=True)
    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()


class TutorArchiveBookSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    title = serializers.CharField()
    grade = serializers.IntegerField()
    language = serializers.CharField()
    format = serializers.CharField()
    license = serializers.CharField()
    license_url = serializers.URLField()
    bytes = serializers.IntegerField()


class TutorTeachingScopeSerializer(serializers.Serializer):
    curriculum = serializers.ChoiceField(choices=CURRICULUM_CHOICES)
    level = serializers.CharField()


class TutorLibraryListResponseSerializer(LibraryListResponseSerializer):
    archive_textbooks = TutorArchiveBookSerializer(many=True)
    teaching_scopes = TutorTeachingScopeSerializer(many=True)


class LibraryPublicationSerializer(serializers.Serializer):
    is_published = serializers.BooleanField()


class PrivateLibraryView(APIView):
    authentication_classes = (SupabaseStudentAuthentication,)
    permission_classes = (IsAuthenticated,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def visible_resources(self):
        return matching_documents(
            LibraryResource.objects.filter(is_published=True, sharing_permitted=True),
            self.request.user.student,
        )

    def serializer_context(self):
        return {}


class LibraryListView(PrivateLibraryView):
    @extend_schema(responses=LibraryListResponseSerializer)
    def get(self, request):
        resources = self.visible_resources()
        query = request.query_params.get("q", "").strip()[:150]
        if query:
            resources = resources.filter(
                Q(title__icontains=query)
                | Q(description__icontains=query)
                | Q(subject__icontains=query)
                | Q(level__icontains=query)
            )
        kind = request.query_params.get("resource_type", "")
        if kind:
            resources = resources.filter(resource_type=kind)
        try:
            page = max(1, min(int(request.query_params.get("page", "1")), 100000))
        except ValueError:
            page = 1
        size = 24
        count = resources.count()
        rows = resources[(page - 1) * size : page * size]
        return Response(
            {
                "results": LibraryReadSerializer(rows, many=True, context=self.serializer_context()).data,
                "count": count,
                "page": page,
                "page_size": size,
            }
        )


class LibraryDownloadView(PrivateLibraryView):
    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    def get(self, request, resource_id):
        resource = get_object_or_404(self.visible_resources(), pk=resource_id)
        inline = isinstance(request, Request) and request.query_params.get("view") == "inline"
        if inline and resource.content_type not in {"application/pdf", "text/plain"}:
            raise ValidationError({"detail": "Download this file to open it in a compatible app."})
        as_attachment = not inline
        content_type = (
            "text/plain; charset=utf-8" if inline and resource.content_type == "text/plain" else resource.content_type
        )
        try:
            storage = resource.file.storage.backend_for(resource.file.name)
            if getattr(storage, "querystring_auth", False):
                # Both private cloud providers use short-lived signed URLs.
                url = storage.url(
                    resource.file.name,
                    parameters={
                        "ResponseContentDisposition": content_disposition_header(as_attachment, resource.original_name),
                        "ResponseContentType": content_type,
                        "ResponseCacheControl": "private, no-store",
                    },
                )
                return HttpResponseRedirect(url)
            return FileResponse(
                resource.file.open("rb"),
                as_attachment=as_attachment,
                filename=resource.original_name,
                content_type=content_type,
            )
        except (OSError, ValueError, BotoCoreError, ClientError) as exc:
            raise LibraryStorageUnavailable from exc


class LibraryStorageUnavailable(APIException):
    status_code = 503
    default_detail = "The Library file service is temporarily unavailable. Please try again."


class TutorLibraryMixin:
    authentication_classes = (SupabaseTutorAuthentication,)

    def teaching_scopes(self):
        if not hasattr(self, "_teaching_scopes"):
            pairs = TutorTeachingScope.objects.filter(tutor=self.request.user, active=True).values_list(
                "curriculum", "level"
            )
            self._teaching_scopes = frozenset((c, level) for c, level in pairs if valid_scope(c, level))
        return self._teaching_scopes

    def can_view_archive_book(self, book):
        # The verified Siyavula archive contains CAPS material only.
        return ("caps", f"Grade {book['grade']}") in self.teaching_scopes()

    def visible_resources(self):
        scopes = self.teaching_scopes()
        if not scopes:
            return LibraryResource.objects.none()
        exact = Q()
        for curriculum, level in sorted(scopes):
            exact |= Q(curriculum=curriculum, level=level)
        return LibraryResource.objects.filter(
            Q(is_published=True, sharing_permitted=True) | Q(uploaded_by=self.request.user), exact
        )

    def serializer_context(self):
        return {"tutor_id": self.request.user.pk}


class TutorLibraryView(TutorLibraryMixin, LibraryListView):
    parser_classes = (MultiPartParser, FormParser)

    @extend_schema(responses=TutorLibraryListResponseSerializer)
    def get(self, request):
        response = super().get(request)
        response.data["archive_textbooks"] = [
            book for book in tutor_textbook_archive.summaries() if self.can_view_archive_book(book)
        ]
        response.data["teaching_scopes"] = [
            {"curriculum": curriculum, "level": level} for curriculum, level in sorted(self.teaching_scopes())
        ]
        return response

    @extend_schema(request=LibraryWriteSerializer, responses={201: LibraryReadSerializer})
    def post(self, request):
        try:
            data = form_data(request, ("file",), purpose="library", owner=f"tutor:{request.user.pk}")
        except DjangoValidationError as exc:
            raise ValidationError({"file": exc.messages}) from exc
        serializer = LibraryWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        scope = (serializer.validated_data["curriculum"], serializer.validated_data["level"])
        if scope not in self.teaching_scopes():
            raise PermissionDenied("Contact Amaris Admin to teach this curriculum and level.")
        try:
            with transaction.atomic():
                resource = serializer.save(uploaded_by=request.user)
        except (OSError, BotoCoreError, ClientError) as exc:
            raise LibraryStorageUnavailable from exc
        return Response(LibraryReadSerializer(resource, context=self.serializer_context()).data, status=201)


class TutorLibraryDownloadView(TutorLibraryMixin, LibraryDownloadView):
    @extend_schema(responses={(200, "application/octet-stream"): bytes, 302: None})
    def get(self, request, resource_id):
        book = tutor_textbook_archive.books().get(resource_id) if tutor_textbook_archive.enabled() else None
        if book is None:
            return super().get(request, resource_id)
        if not self.can_view_archive_book(book):
            raise Http404
        inline = request.query_params.get("view") == "inline"
        if inline and book["format"] != "pdf":
            raise ValidationError({"detail": "Download this EPUB to open it with an ebook reader."})
        try:
            url = tutor_textbook_archive.signed_book_url(book, inline=inline)
        except (OSError, ValueError, BotoCoreError, ClientError) as exc:
            raise LibraryStorageUnavailable from exc
        return HttpResponseRedirect(url)


class TutorLibraryUpdateView(TutorLibraryMixin, PrivateLibraryView):
    parser_classes = (JSONParser,)

    @extend_schema(request=LibraryPublicationSerializer, responses=LibraryReadSerializer)
    def patch(self, request, resource_id):
        resource = get_object_or_404(self.visible_resources(), pk=resource_id, uploaded_by=request.user)
        serializer = LibraryPublicationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resource.is_published = serializer.validated_data["is_published"]
        resource.save(update_fields=["is_published", "updated_at"])
        return Response(LibraryReadSerializer(resource, context=self.serializer_context()).data)
