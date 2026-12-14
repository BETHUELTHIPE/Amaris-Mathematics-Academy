"""Single-use learner setup for the school pilot; tokens never appear in server URLs."""

import hashlib
import hmac
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables

from amaris_cms.email_letterhead import send_mail

from .models import LearnerEnrollment, LearnerSetupInvite, UploadJob
from .setup_admin_alerts import record_admin_alerts

TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_-]{43}")
TERMS_VERSION = "school-learner-terms-v1"


class InvalidSetupLink(Exception):
    pass


def enabled():
    return (
        settings.SCHOOLS_PORTAL_ENABLED
        and settings.SCHOOLS_DEPLOYMENT_ENV == "staging"
        and settings.SCHOOLS_SETUP_LINKS_ENABLED
    )


def recipient(learner):
    return learner.learner_email or (learner.parent_email if learner.minor_on_upload else "")


def _recipient_digest(value):
    return salted_hmac("amaris-school-setup-recipient-v1", value.casefold(), algorithm="sha256").hexdigest()


def _lock_learner(learner_id):
    return (
        LearnerEnrollment.objects.select_for_update(of=("self",))
        .select_related(
            "school",
            "upload",
        )
        .get(pk=learner_id)
    )


def _ready(learner):
    return (
        learner.school.approved_at
        and learner.school.exam_body_verified_at
        and learner.upload.school_id == learner.school_id
        and learner.upload.status == UploadJob.Status.SUCCEEDED
        and learner.upload.confirmed_at
        and (not learner.minor_on_upload or (learner.upload.consent_at and learner.upload.consent_version))
    )


def _eligible(row, learner, *, now):
    return bool(
        _ready(learner)
        and not learner.account_id
        and not row.consumed_at
        and not row.revoked_at
        and row.expires_at > now
        and recipient(learner)
        and hmac.compare_digest(row.recipient_digest, _recipient_digest(recipient(learner)))
    )


@sensitive_variables("raw", "link", "address")
def send_setup_invite(learner_id, *, reissue=False):
    if not enabled() or not settings.SCHOOLS_PORTAL_EMAIL_ENABLED:
        return False
    origin = settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/")
    url = urlsplit(origin)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.path
        or url.query
        or url.fragment
    ):
        return False
    raw = secrets.token_urlsafe(32)
    now = timezone.now()
    with transaction.atomic():
        try:
            learner = _lock_learner(learner_id)
        except LearnerEnrollment.DoesNotExist:
            return False
        address = recipient(learner)
        if not address or learner.account_id or not _ready(learner):
            return False
        active = learner.setup_invites.filter(consumed_at__isnull=True, revoked_at__isnull=True, expires_at__gt=now)
        if learner.setup_invites.exists() and not reissue:
            return False
        if reissue and learner.setup_invites.filter(created_at__gt=now - timedelta(minutes=10)).exists():
            return False
        active.update(revoked_at=now)
        invite = LearnerSetupInvite.objects.create(
            learner=learner,
            token_digest=hashlib.sha256(raw.encode()).hexdigest(),
            recipient_digest=_recipient_digest(address),
            expires_at=now + timedelta(hours=settings.SCHOOLS_SETUP_LINK_HOURS),
        )
    # A fragment is processed only by the page script, never sent in a GET or Referer.
    link = origin + reverse("school_portal:learner-setup") + "#" + raw
    greeting = (
        "A learner registered by your school can set up their Amaris account."
        if not learner.learner_email
        else ("Your school has registered you for an Amaris learner account.")
    )
    try:
        count = send_mail(
            "Set up your Amaris learner sign-in",
            greeting
            + f"\n\nSign-in username: learner-{learner.pk.hex}\n\n"
            + "Open this one-time link to choose a password:\n"
            + link
            + "\n\nAmaris never emails learner passwords. If this is unexpected, do not share or open the link.",
            settings.DEFAULT_FROM_EMAIL,
            [address],
            fail_silently=False,
            action_url=link,
            action_label="Set up your learner account",
        )
    except Exception:
        # The provider might have accepted it. A still-valid token avoids an ambiguous double-send.
        return False
    if count != 1:
        LearnerSetupInvite.objects.filter(pk=invite.pk).update(
            delivery=LearnerSetupInvite.Delivery.FAILED, revoked_at=now
        )
        return False
    LearnerSetupInvite.objects.filter(pk=invite.pk).update(
        delivery=LearnerSetupInvite.Delivery.SENT, smtp_accepted_at=timezone.now()
    )
    return True


@sensitive_variables("raw", "password")
@transaction.atomic
def redeem(*, raw, password, accept_terms):
    if not enabled() or not TOKEN_PATTERN.fullmatch(raw):
        raise InvalidSetupLink
    key = hashlib.sha256(raw.encode()).hexdigest()
    pk = LearnerSetupInvite.objects.filter(token_digest=key).values_list("learner_id", flat=True).first()
    if not pk:
        raise InvalidSetupLink
    learner = _lock_learner(pk)
    try:
        invite = LearnerSetupInvite.objects.select_for_update().get(token_digest=key, learner=learner)
    except LearnerSetupInvite.DoesNotExist as exc:
        raise InvalidSetupLink from exc
    now = timezone.now()
    if not _eligible(invite, learner, now=now):
        raise InvalidSetupLink
    if not learner.minor_on_upload and not accept_terms:
        raise ValidationError("Adult learners must accept the learner access terms.")
    user_model = get_user_model()
    # Opaque account names keep siblings distinct even when using the same guardian inbox.
    account = user_model(
        username=f"learner-{learner.pk.hex}",
        email=learner.learner_email or "",
        first_name=learner.first_name,
        last_name=learner.last_name,
        is_active=False,
        is_staff=False,
        is_superuser=False,
    )
    if len(password) < 14 or len(password) > 128:
        raise ValidationError("Choose a password between 14 and 128 characters.")
    validate_password(password, user=account)
    account.set_password(password)
    account.save()
    learner.account = account
    fields = ["account"]
    if not learner.minor_on_upload:
        learner.adult_consent_at = now
        learner.adult_consent_version = TERMS_VERSION
        fields += ["adult_consent_at", "adult_consent_version"]
    learner.save(update_fields=fields)
    invite.consumed_at = now
    invite.save(update_fields=("consumed_at",))
    learner.setup_invites.exclude(pk=invite.pk).filter(
        consumed_at__isnull=True,
        revoked_at__isnull=True,
    ).update(revoked_at=now)
    record_admin_alerts(invite)
    return account
