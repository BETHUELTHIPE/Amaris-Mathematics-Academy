"""Verified Django tutor sessions. Supabase identities require an explicit adapter."""

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from .activity import ActivityLogger
from .tutor_ops_services import record_verified_access


@receiver(user_logged_in, dispatch_uid="school_activity_tutor_signed_in")
def tutor_signed_in(sender, user, **kwargs):
    if user and user.is_active:
        record_verified_access(ActivityLogger.tutor(user=user, event_type="login"))


@receiver(user_logged_out, dispatch_uid="school_activity_tutor_signed_out")
def tutor_signed_out(sender, user, **kwargs):
    if user and user.is_active:
        record_verified_access(ActivityLogger.tutor(user=user, event_type="logout"))
