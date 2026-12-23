"""Paid learner topic requests; no browser-generated video or raw source URLs."""

import json
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from .math_required_curriculum import CurriculumUnavailable, required_context
from .math_student_scope import require_scope
from .math_topic_lesson import LESSON_SECONDS, archive_context
from .math_tutor_assets import MathTutorAsset
from .math_tutor_assets import MathTutorGeneration as Generation
from .math_tutor_quota import quota_status, start_generation
from .math_tutor_vault import assets_bucket, s3
from .math_tutor_views import MathTutorBase, Unavailable, reserve_usage
from .models import StudentRecord


class TopicInput(serializers.Serializer):
    attempt = serializers.UUIDField()
    grade = serializers.IntegerField(min_value=2, max_value=12)
    subject = serializers.ChoiceField(choices=("mathematics", "mathematical-literacy"))
    language = serializers.ChoiceField(choices=("en", "af"), default="en")
    curriculum = serializers.ChoiceField(choices=("caps", "ieb", "ncv"), default="caps")
    topic = serializers.CharField(max_length=100)
    lesson_kind = serializers.ChoiceField(choices=("teach", "exam_review"), default="exam_review")

    def validate(self, attrs):
        grade, curriculum = attrs["grade"], attrs["curriculum"]
        if (curriculum == "ncv" and grade not in (2, 3, 4)) or (
            curriculum != "ncv" and (grade not in range(7, 13) or (grade < 10 and attrs["subject"] != "mathematics"))
        ):
            raise serializers.ValidationError("Select a valid curriculum, grade or NC(V) level and subject.")
        return attrs


def topic_sources(fields):
    try:
        client = s3()
        curriculum = required_context(
            client,
            grade=fields["grade"],
            subject=fields["subject"],
            language=fields["language"],
            topic=fields["topic"],
            curriculum=fields.get("curriculum", "caps"),
        )
        archive = None if fields.get("lesson_kind") == "teach" else archive_context(client, curriculum)
        return curriculum, archive
    except CurriculumUnavailable:
        message = (
            "Approved curriculum material for this grade and topic is unavailable."
            if fields.get("lesson_kind") == "teach"
            else "Complete approved curriculum and examination archive unavailable."
        )
        raise Unavailable(message) from None


def topic_status(row, student):
    asset = MathTutorAsset.objects.filter(generation=row, student=student, status="ready").first()
    return {
        "generation_id": str(row.pk),
        "stage": row.stage,
        "duration_seconds": row.topic_duration_ms / 1000 if row.topic_duration_ms is not None and asset else None,
        "max_duration_seconds": LESSON_SECONDS,
        "lesson_kind": row.topic_request.get("lesson_kind", "exam_review"),
        "topic": row.topic_request["topic"],
        "grade": row.topic_request["grade"],
        "curriculum": row.topic_request["curriculum"],
        "subject": row.topic_request["subject"],
        "asset_id": str(asset.pk) if asset else None,
        **quota_status(student),
    }


class TopicStatusOutput(serializers.Serializer):
    """Documents the response built by ``topic_status``."""

    generation_id = serializers.UUIDField()
    stage = serializers.ChoiceField(choices=Generation.Stage.choices)
    duration_seconds = serializers.FloatField(allow_null=True)
    max_duration_seconds = serializers.IntegerField()
    lesson_kind = serializers.ChoiceField(choices=("teach", "exam_review"))
    topic = serializers.CharField()
    grade = serializers.IntegerField()
    curriculum = serializers.CharField()
    subject = serializers.CharField()
    asset_id = serializers.UUIDField(allow_null=True)
    videos_limit = serializers.IntegerField()
    videos_remaining = serializers.IntegerField()
    videos_reset_at = serializers.DateTimeField()


class TopicListOutput(serializers.Serializer):
    items = TopicStatusOutput(many=True)


class TopicLessonBase(MathTutorBase):
    parser_classes = (JSONParser,)

    def allow_topic(self):
        self.allow_feature()
        if not settings.AMARIS_MATH_TOPIC_LESSONS_ENABLED:
            raise Unavailable("Full-topic lessons are not yet available.")
        assets_bucket()

    def visible_lessons(self):
        scope = require_scope(self.student)
        return Generation.objects.filter(
            student=self.student, topic_request__curriculum=scope.curriculum, topic_request__grade=scope.level
        )


class TopicLessonView(TopicLessonBase):
    @extend_schema(request=TopicInput, responses={200: TopicStatusOutput, 201: TopicStatusOutput})
    def post(self, request):
        self.allow_topic()
        form = TopicInput(data=request.data)
        form.is_valid(raise_exception=True)
        fields = form.validated_data
        scope = require_scope(self.student)
        if not scope.allows_topic(fields):
            raise PermissionDenied("Choose a topic in your registered curriculum and level.")
        # Canonical request uses the approved topic, not free-text identity.
        curriculum, archive = topic_sources(fields)
        metadata = {
            "curriculum": fields["curriculum"],
            "grade": fields["grade"],
            "subject": fields["subject"],
            "language": fields["language"],
            "topic": curriculum["topic"]["id"],
            "curriculum_hash": curriculum["release_sha256"],
            "archive_hash": archive["release_sha256"] if archive is not None else None,
        }
        if fields["lesson_kind"] == "teach":
            metadata["lesson_kind"] = "teach"
        token = "topic-v1:" + json.dumps(metadata, sort_keys=True)
        with transaction.atomic():
            StudentRecord.objects.select_for_update().only("pk").get(pk=self.student.pk)
            existing = Generation.objects.filter(student=self.student, attempt=fields["attempt"]).first()
            if existing is not None:
                if existing.topic_request != metadata:
                    raise ValidationError("This request ID belongs to a different lesson.")
                return Response(topic_status(existing, self.student))
            # Expired jobs cannot block a learner indefinitely. Invalidate any stale claim.
            Generation.objects.filter(student=self.student, expires_at__lte=timezone.now()).exclude(
                topic_request={}
            ).exclude(stage__in=(Generation.Stage.READY, Generation.Stage.FAILED)).update(
                stage=Generation.Stage.FAILED, render_claim=None, claimed_at=None
            )
            active = (
                Generation.objects.filter(
                    student=self.student, topic_request__curriculum=scope.curriculum, topic_request__grade=scope.level
                )
                .exclude(stage__in=(Generation.Stage.READY, Generation.Stage.FAILED))
                .first()
            )
            if active:
                if active.topic_request == metadata:
                    return Response(topic_status(active, self.student))
                raise ValidationError("Finish your current topic video before requesting another.")
            reserve_usage(self.student, "topic")
            row, _, created = start_generation(self.student, fields["attempt"], token)
            if not created:
                raise ValidationError("Request ID already in use.")
            row.topic_request = metadata
            row.stage = Generation.Stage.QUEUED
            row.expires_at = timezone.now() + timedelta(hours=2)
            row.save(update_fields=("topic_request", "stage", "expires_at"))
            from .math_topic_tasks import enqueue_topic

            transaction.on_commit(lambda: enqueue_topic(row.pk))
        return Response(topic_status(row, self.student), status=201)

    @extend_schema(operation_id="v1_student_math_tutor_topics_list", responses=TopicListOutput)
    def get(self, request):
        self.allow_topic()
        rows = self.visible_lessons().order_by("-created_at")[:20]
        return Response({"items": [topic_status(row, self.student) for row in rows]})


class TopicLessonStatusView(TopicLessonBase):
    @extend_schema(operation_id="v1_student_math_tutor_topics_retrieve", responses=TopicStatusOutput)
    def get(self, request, generation_id):
        self.allow_topic()
        return Response(topic_status(get_object_or_404(self.visible_lessons(), pk=generation_id), self.student))
