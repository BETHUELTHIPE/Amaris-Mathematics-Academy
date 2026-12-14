"""A school-paid path into explicitly included Academy material, not the retail API."""

import os

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_http_methods, require_safe

from content.models import Course, Lesson, VideoAsset

from .activity import ActivityLogger
from .billing import current_paid_seat
from .learner_auth import SchoolLearnerBackend
from .learner_views import BACKEND
from .school_academy_media import asset_name, school_video_response
from .views import _limit


def _learner(request):
    if (
        not settings.SCHOOLS_ACADEMY_ENABLED
        or settings.SCHOOLS_DEPLOYMENT_ENV != "staging"
        or request.session.get("_auth_user_backend") != BACKEND
        or not request.user.is_authenticated
    ):
        raise Http404
    learner = SchoolLearnerBackend._query().filter(account_id=request.user.pk).first()
    if not learner or not SchoolLearnerBackend._eligible(learner) or not current_paid_seat(learner):
        raise Http404
    if not academy_visible(learner):
        raise Http404
    return learner


def academy_visible(learner):
    if not settings.SCHOOLS_ACADEMY_ENABLED or settings.SCHOOLS_DEPLOYMENT_ENV != "staging":
        return False
    if settings.SCHOOLS_ACADEMY_SYNTHETIC_ONLY:
        chosen_email = learner.learner_email or learner.parent_email
        return learner.school.admin_email.casefold().endswith("@example.test") and (
            chosen_email or ""
        ).casefold().endswith("@example.test")
    return os.getenv("AWS_REGION") == "af-south-1" and settings.SCHOOLS_ACADEMY_RESIDENCY_VERIFIED


def _courses():
    courses = Course.objects.filter(
        Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
        is_published=True,
        status=Course.Status.PUBLISHED,
        school_grant__enabled=True,
    )
    if settings.SCHOOLS_ACADEMY_SYNTHETIC_ONLY:
        courses = courses.filter(slug__startswith="school-qa-")
    return courses


def _lessons(course):
    return Lesson.objects.filter(
        Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
        module__course=course,
        module__is_published=True,
        is_published=True,
    ).select_related("module", "video")


def _private(response):
    add_never_cache_headers(response)
    response["Referrer-Policy"] = "no-referrer"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _playable(lesson):
    video = lesson.video
    return bool(video and video.is_live and video.provider == VideoAsset.Provider.S3 and asset_name(video))


@require_safe
def library(request):
    _learner(request)
    courses = _courses().order_by("order", "title", "pk")
    return _private(render(request, "school_portal/academy_library.html", {"courses": courses[:100]}))


@require_safe
def course_detail(request, course_id):
    _learner(request)
    course = get_object_or_404(_courses(), pk=course_id)
    return _private(
        render(request, "school_portal/academy_course.html", {"course": course, "lessons": _lessons(course)[:200]})
    )


@require_safe
def lesson_detail(request, course_id, lesson_id):
    learner = _learner(request)
    course = get_object_or_404(_courses(), pk=course_id)
    lesson = get_object_or_404(_lessons(course), pk=lesson_id)
    response = _private(
        render(
            request,
            "school_portal/academy_lesson.html",
            {
                "course": course,
                "lesson": lesson,
                "playable": _playable(lesson),
            },
        )
    )
    if request.method == "GET":
        ActivityLogger.learner(user=request.user, learner=learner, event_type="lesson_opened", object_ref=lesson.pk)
    return response


@require_http_methods(("GET", "HEAD"))
def lesson_video(request, course_id, lesson_id):
    learner = _learner(request)
    course = get_object_or_404(_courses(), pk=course_id)
    lesson = get_object_or_404(_lessons(course), pk=lesson_id)
    if not _playable(lesson):
        raise Http404
    if not _limit(request, f"school-academy-video:{learner.pk}", 160):
        return _private(HttpResponse("Please wait before requesting more video data.", status=429))
    response = _private(school_video_response(request, lesson.video))
    if request.method == "GET" and response.status_code in (200, 206):
        try:
            first_request = cache.add(f"school-video-request:{learner.pk}:{lesson.video.pk}", True, timeout=900)
        except Exception:
            first_request = False
        if first_request:
            ActivityLogger.learner(
                user=request.user,
                learner=learner,
                event_type="video_requested",
                object_ref=lesson.video.pk,
            )
    return response
