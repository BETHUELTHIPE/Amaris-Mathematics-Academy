"""Durable full-topic job; only the verified worker may publish."""

import base64
import logging
import uuid
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .math_student_scope import student_scope
from .math_topic_lesson import LESSON_SECONDS, TopicLessonRejected, generate_story
from .math_topic_render import render_topic
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration as Generation

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=65)
MAX_BYTES = 180 * 1024 * 1024


def topic_grade(request):
    prefix = "ncv-level-" if request.get("curriculum") == "ncv" else "grade-"
    return prefix + str(request["grade"])


def enqueue_topic(pk):
    try:
        render_topic_lesson.apply_async(args=[str(pk)], queue="math-topic", retry=False)
    except Exception:
        Generation.objects.filter(pk=pk, stage=Generation.Stage.QUEUED, render_attempts=0).update(
            stage=Generation.Stage.FAILED
        )
        logger.warning("Topic lesson queue unavailable")


@transaction.atomic
def claim_topic(pk):
    row = Generation.objects.select_for_update().filter(pk=pk).exclude(topic_request={}).first()
    if not row or row.stage in (Generation.Stage.READY, Generation.Stage.FAILED):
        return None, 0
    now = timezone.now()
    if row.claimed_at and row.claimed_at + LEASE > now:
        return None, max(5, int((row.claimed_at + LEASE - now).total_seconds()) + 1)
    if row.expires_at <= now or row.render_attempts >= 2:
        row.stage = Generation.Stage.FAILED
        row.render_claim = None
        row.claimed_at = None
        row.save(update_fields=("stage", "render_claim", "claimed_at"))
        return None, 0
    row.stage = Generation.Stage.CHECKING
    row.render_claim = uuid.uuid4()
    row.claimed_at = now
    row.render_attempts += 1
    row.save(update_fields=("stage", "render_claim", "claimed_at", "render_attempts"))
    return row, 0


def advance(row, stage):
    if Generation.objects.filter(pk=row.pk, render_claim=row.render_claim).update(stage=stage) != 1:
        raise TopicLessonRejected("Generation claim lost")


def sources(row):
    from .math_topic_views import topic_sources
    from .math_tutor_views import paid_access

    if (
        not settings.AMARIS_MATH_TOPIC_LESSONS_ENABLED
        or not settings.AMARIS_MATH_TUTOR_ENABLED
        or not row.student.is_active
        or not paid_access(row.student)
    ):
        raise TopicLessonRejected("Topic entitlement unavailable")
    scope = student_scope(row.student)
    # A teacher may have changed to another grade since they asked, when this was checked too.
    if not row.student.is_teacher and (scope is None or not scope.allows_topic(row.topic_request)):
        raise TopicLessonRejected("Topic entitlement unavailable")
    curriculum, archive = topic_sources(row.topic_request)
    if (
        curriculum["release_sha256"] != row.topic_request["curriculum_hash"]
        or (archive["release_sha256"] if archive is not None else None) != row.topic_request["archive_hash"]
    ):
        raise TopicLessonRejected("Approved source release changed")
    return curriculum, archive


@transaction.atomic
def publish(row, asset_id, key, digest, size, duration_ms):
    locked = Generation.objects.select_for_update().get(pk=row.pk)
    if (
        locked.render_claim != row.render_claim
        or locked.stage != Generation.Stage.SAVING
        or locked.expires_at <= timezone.now()
    ):
        raise TopicLessonRejected("Generation claim lost")
    # Recheck access and release before exposing any object.
    sources(locked)
    Asset.objects.create(
        id=asset_id,
        student=locked.student,
        generation=locked,
        kind=Asset.Kind.LESSON,
        status=Asset.Status.READY,
        grade=topic_grade(locked.topic_request),
        curriculum=locked.topic_request["curriculum"],
        topic=locked.topic_request["topic"],
        key=key,
        mime="video/mp4",
        byte_count=size,
    )
    locked.stage = Generation.Stage.READY
    locked.verification_digest = digest
    locked.topic_duration_ms = duration_ms
    locked.verified_at = timezone.now()
    locked.claimed_at = None
    locked.render_claim = None
    locked.save(
        update_fields=("stage", "verification_digest", "verified_at", "claimed_at", "render_claim", "topic_duration_ms")
    )


def build_and_publish(row):
    from .math_tutor_vault import assets_bucket, build_key, s3

    curriculum, archive = sources(row)
    story = generate_story(curriculum, archive)
    advance(row, Generation.Stage.RENDERING)
    with TemporaryDirectory(prefix="amaris-topic-") as folder:
        movie, digest, duration_ms = render_topic(Path(folder), story, curriculum, archive)
        if type(duration_ms) is not int or not 0 < duration_ms <= LESSON_SECONDS * 1000:
            raise TopicLessonRejected("Video exceeds the verified duration limit")
        size = movie.stat().st_size
        if not 8 <= size <= MAX_BYTES:
            raise TopicLessonRejected("Video size outside private vault limit")
        checksum = base64.b64encode(bytes.fromhex(digest)).decode("ascii")
        advance(row, Generation.Stage.VERIFYING)
        sources(row)
        advance(row, Generation.Stage.SAVING)
        asset_id = uuid.uuid4()
        key = build_key(row.student, topic_grade(row.topic_request), row.topic_request["topic"], asset_id)
        bucket, client = assets_bucket(), s3()
        attempted = False
        try:
            with movie.open("rb") as body:
                attempted = True
                client.put_object(
                    Bucket=bucket,
                    Key=key,
                    Body=body,
                    ContentLength=size,
                    ContentType="video/mp4",
                    ServerSideEncryption="AES256",
                    CacheControl="private, no-store",
                    ChecksumSHA256=checksum,
                    Metadata={"sha256": digest},
                    IfNoneMatch="*",
                )
            info = client.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED")
            if (
                info["ContentLength"] != size
                or info["ContentType"] != "video/mp4"
                or info.get("ChecksumSHA256") != checksum
                or info.get("Metadata", {}).get("sha256") != digest
            ):
                raise TopicLessonRejected("Private object checksum mismatch")
            publish(row, asset_id, key, digest, size, duration_ms)
        except Exception:
            if attempted and not Asset.objects.filter(pk=asset_id, status=Asset.Status.READY).exists():
                try:
                    client.delete_object(Bucket=bucket, Key=key)
                except Exception:
                    logger.warning("Unpublished topic object cleanup required")
            raise


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    ignore_result=True,
    soft_time_limit=3500,
    time_limit=3600,
    max_retries=2,
)
def render_topic_lesson(self, job_id):
    if not settings.AMARIS_MATH_TOPIC_LESSONS_ENABLED:
        return
    try:
        row, delay = claim_topic(job_id)
    except (ValueError, Generation.DoesNotExist):
        return
    if delay:
        raise self.retry(countdown=delay)
    if row is None:
        return
    try:
        build_and_publish(row)
    except Exception:
        Generation.objects.filter(pk=row.pk, render_claim=row.render_claim).update(
            stage=Generation.Stage.FAILED, render_claim=None, claimed_at=None
        )
        logger.warning("Topic lesson was not published")
