"""Separate learner sessions; never use these credentials on the Django staff entry point."""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import BaseBackend

from .billing import current_paid_seat
from .learner_setup import _ready, enabled
from .models import LearnerEnrollment


class SchoolLearnerBackend(BaseBackend):
    @staticmethod
    def _eligible(learner):
        from django.conf import settings

        user = learner.account
        return bool(
            enabled()
            and user
            and not user.is_active
            and not user.is_staff
            and not user.is_superuser
            and _ready(learner)
            and (learner.minor_on_upload or (learner.adult_consent_at and learner.adult_consent_version))
            and (not settings.SCHOOLS_LEARNER_PAYMENT_GATE or current_paid_seat(learner))
        )

    def authenticate(self, request, username=None, password=None, school_learner=False, **_):
        if school_learner is not True or not enabled() or not username or not password:
            return None
        if "@" in username:
            # A guardian address is never an alias, even if it is shared among siblings.
            learner = self._query().filter(learner_email__iexact=username, account__email__iexact=username).first()
        else:
            learner = self._query().filter(account__username__iexact=username).first()
        if not learner:
            # Use the default hasher even for an unknown username.
            get_user_model()().set_password(password)
            return None
        if learner.account.check_password(password) and self._eligible(learner):
            return learner.account
        return None

    def get_user(self, user_id):
        if not enabled():
            return None
        learner = self._query().filter(account_id=user_id).first()
        return learner.account if learner and self._eligible(learner) else None

    @staticmethod
    def _query():
        return LearnerEnrollment.objects.select_related("account", "school", "upload")
