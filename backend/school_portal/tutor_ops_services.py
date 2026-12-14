"""Trusted adapters for tutor operations; never infer attendance from a booking."""

import logging

from django.db import transaction
from django.db.models import Q

from .models import ActivityEvent
from .tutor_ops_models import TutorAccessEvent, TutorProfile

logger = logging.getLogger(__name__)


def record_verified_access(event):
    """Mirror a verified Django auth event only for an explicitly linked tutor."""
    if event is None or event.role != ActivityEvent.Role.TUTOR or event.event_type not in {"login", "logout"}:
        return None
    try:
        with transaction.atomic():
            profile = (
                TutorProfile.objects.active().select_for_update().filter(user_id=event.user_id, status="active").first()
            )
            if profile is None:
                return None
            result, created = TutorAccessEvent.objects.get_or_create(
                legacy_event=event,
                defaults={"tutor": profile, "event_type": event.event_type, "occurred_at": event.occurred_at},
            )
            if created and event.event_type == "login":
                TutorProfile.objects.filter(pk=profile.pk).filter(
                    Q(last_login_at__isnull=True) | Q(last_login_at__lt=event.occurred_at),
                ).update(last_login_at=event.occurred_at, updated_at=event.occurred_at)
            return result
    except Exception:
        # A tracking outage must not break sign-in. Log no accounts, IPs or addresses.
        logger.warning("Tutor operations access recording unavailable.")
        return None


def video_view_count(video):
    """Count accepted student events bound to the exact video identifier."""
    return ActivityEvent.objects.filter(
        role=ActivityEvent.Role.STUDENT,
        event_type="video_watched",
        object_type="video",
        object_ref=str(video.pk),
    ).count()
