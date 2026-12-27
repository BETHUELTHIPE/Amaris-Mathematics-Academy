"""Durable, paid-owner-only correction rendering without Celery Beat."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .math_activity_models import MathTutorActivity
from .math_correction_quality import (
    ArtifactRejected,
    CorrectionRejected,
    canonical_story,
    lesson_title,
    render_canonical_video,
    verify_video,
)
from .math_student_scope import student_scope
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration as Generation

logger = logging.getLogger(__name__)
MAX_RENDER_ATTEMPTS = 2
LEASE = timedelta(minutes=12)


def queue_verified_correction(record, student, solution):
    """Run inside the reservation transaction; one click/replay spends one slot."""
    from rest_framework.exceptions import ValidationError

    from .math_tutor_views import Unavailable

    if not record.stage:
        activity = (
            MathTutorActivity.objects.select_related("photo", "mark_review")
            .filter(pk=record.activity_id, student=student)
            .first()
        )
        if activity is None or str(activity.photo_id) != solution.get("source"):
            raise ValidationError("This video must use the photo that was marked.")
        try:
            _, context_digest = canonical_story(activity)
        except CorrectionRejected:
            raise ValidationError("Open the current marked corrections before creating this lesson.") from None
        if Asset.objects.filter(generation=record).exists():
            raise ValidationError("Start a new verified correction attempt from your current marked activity.")
        record.context_digest = context_digest
        record.stage = Generation.Stage.QUEUED
        record.save(update_fields=("stage", "context_digest"))

        def send():
            try:
                render_verified_correction.apply_async(args=(str(record.pk),), queue="default", retry=False)
            except Exception:
                logger.warning("verified correction task publish failed")
                Generation.objects.filter(pk=record.pk, stage=Generation.Stage.QUEUED, render_attempts=0).update(
                    stage=Generation.Stage.FAILED
                )

        transaction.on_commit(send)
    elif record.stage not in Generation.Stage.values:
        raise Unavailable()
    return record.stage


@transaction.atomic
def _claim(job_id):
    row = Generation.objects.select_for_update().get(pk=job_id)
    if not row.stage or row.stage in (Generation.Stage.READY, Generation.Stage.FAILED):
        return None, 0
    now = timezone.now()
    if row.claimed_at is not None and row.claimed_at + LEASE > now:
        return None, max(5, int((row.claimed_at + LEASE - now).total_seconds()) + 1)
    if row.render_attempts >= MAX_RENDER_ATTEMPTS or row.expires_at + timedelta(minutes=15) <= now:
        row.stage = Generation.Stage.FAILED
        row.claimed_at = None
        row.render_claim = None
        row.save(update_fields=("stage", "claimed_at", "render_claim"))
        return None, 0
    row.stage = Generation.Stage.CHECKING
    row.render_attempts += 1
    row.claimed_at = now
    row.render_claim = uuid.uuid4()
    row.save(update_fields=("stage", "claimed_at", "render_claim", "render_attempts"))
    return row, 0


def _advance(row, stage):
    claimed = Generation.objects.filter(pk=row.pk, render_claim=row.render_claim).update(stage=stage)
    if claimed != 1:
        raise CorrectionRejected("claim_lost")


def _snapshot(row, *, lock=False):
    from .math_tutor_views import paid_access

    if (
        not settings.AMARIS_MATH_VERIFIED_CORRECTION_ENABLED
        or not settings.AMARIS_MATH_TUTOR_ENABLED
        or not settings.AMARIS_MATH_ACTIVITY_ENABLED
        or not row.student.is_active
        or not paid_access(row.student)
    ):
        raise CorrectionRejected("not_entitled")
    activities = MathTutorActivity.objects.select_related("photo", "mark_review")
    if lock:
        activities = activities.select_for_update(of=("self",))
    activity = activities.filter(pk=row.activity_id, student=row.student).first()
    scope = student_scope(row.student)
    if activity is None or activity.photo is None:
        raise CorrectionRejected("wrong_activity")
    # A teacher may have changed to another grade since they asked, when this was checked too.
    if not row.student.is_teacher and (
        scope is None
        or not scope.allows_activity(activity.track, activity.level)
        or (activity.photo.curriculum, activity.photo.grade) != (scope.curriculum, scope.grade_key)
    ):
        raise CorrectionRejected("wrong_activity")
    scenes, current = canonical_story(activity)
    if current != row.context_digest:
        raise CorrectionRejected("activity_changed")
    return activity, scenes


@transaction.atomic
def _publish(row, asset_id, key, digest, size):
    locked = Generation.objects.select_for_update().get(pk=row.pk)
    if locked.render_claim != row.render_claim or locked.stage != Generation.Stage.SAVING:
        raise CorrectionRejected("claim_lost")
    activity, _ = _snapshot(locked, lock=True)
    grade = (
        "ncv-level-" + activity.level
        if activity.track.startswith("ncv-")
        else "grade-" + activity.level if activity.track.startswith(("caps-", "ieb-")) else "tvet"
    )
    asset = Asset.objects.create(
        id=asset_id,
        student=locked.student,
        generation=locked,
        source=activity.photo,
        kind=Asset.Kind.LESSON,
        status=Asset.Status.READY,
        grade=grade,
        curriculum=activity.track.partition("-")[0],
        topic=activity.topic,
        key=key,
        mime="video/mp4",
        byte_count=size,
    )
    locked.stage = Generation.Stage.READY
    locked.verification_digest = digest
    locked.verified_at = timezone.now()
    locked.claimed_at = None
    locked.render_claim = None
    locked.save(update_fields=("stage", "verification_digest", "verified_at", "claimed_at", "render_claim"))
    if getattr(settings, "AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED", False):
        from .math_correction_notifications import enqueue_verified_correction

        enqueue_verified_correction(asset.pk)


def _render(row):
    from .math_tutor_vault import assets_bucket, aws_storage, build_key, s3
    from .math_tutor_views import reserve_usage

    activity, scenes = _snapshot(row)
    for _ in scenes:
        reserve_usage(row.student, "narration")
    _advance(row, Generation.Stage.RENDERING)
    with TemporaryDirectory(prefix="amaris-correction-") as temp:
        movie, expected = render_canonical_video(Path(temp), scenes, title=lesson_title(activity.topic, row.created_at))
        _advance(row, Generation.Stage.VERIFYING)
        digest, checksum = verify_video(movie, expected)
        _snapshot(row)
        _advance(row, Generation.Stage.SAVING)
        asset_id = uuid.uuid4()
        grade = (
            "ncv-level-" + activity.level
            if activity.track.startswith("ncv-")
            else "grade-" + activity.level if activity.track.startswith(("caps-", "ieb-")) else "tvet"
        )
        key = build_key(row.student, grade, activity.topic, asset_id)
        size = movie.stat().st_size
        bucket = assets_bucket()
        uploaded = False
        try:
            with aws_storage(), movie.open("rb") as data:
                client = s3()
                uploaded = True
                client.put_object(
                    Bucket=bucket,
                    Key=key,
                    Body=data,
                    ContentLength=size,
                    ContentType="video/mp4",
                    CacheControl="private, no-store",
                    ServerSideEncryption="AES256",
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
                    raise ArtifactRejected("storage_did_not_verify")
            _publish(row, asset_id, key, digest, size)
        except Exception:
            # The key is unique per render attempt. Never delete a successfully
            # published lesson, including after an unknown DB commit outcome.
            if uploaded and not Asset.objects.filter(pk=asset_id, status=Asset.Status.READY).exists():
                try:
                    with aws_storage():
                        s3().delete_object(Bucket=bucket, Key=key)
                except Exception:
                    logger.warning("unpublished private correction cleanup needs attention")
            raise


@shared_task(
    bind=True,
    ignore_result=True,
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=620,
    time_limit=650,
    max_retries=3,
)
def render_verified_correction(self, job_id):
    if not settings.AMARIS_MATH_VERIFIED_CORRECTION_ENABLED:
        return
    try:
        row, delay = _claim(job_id)
    except (ValueError, Generation.DoesNotExist):
        return
    if delay:
        raise self.retry(countdown=delay)
    if row is None:
        return
    retry = False
    try:
        _render(row)
        return
    except CorrectionRejected:
        pass
    except Exception:
        # The provider, FFmpeg or storage may be transient. Retry the same
        # durable attempt once; never repeat quota allocation or send notices.
        retry = row.render_attempts < MAX_RENDER_ATTEMPTS and self.request.retries < self.max_retries
    Generation.objects.filter(pk=row.pk, render_claim=row.render_claim).update(
        stage=Generation.Stage.QUEUED if retry else Generation.Stage.FAILED,
        claimed_at=None,
        render_claim=None,
    )
    if retry:
        raise self.retry(countdown=8)
    logger.warning("verified correction lesson not published")
