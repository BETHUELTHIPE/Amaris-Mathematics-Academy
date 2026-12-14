from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.files.storage import InMemoryStorage
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .billing import current_paid_seat, issue_invoice, record_payfast
from .learner_setup import send_setup_invite
from .models import Institution, LearnerEnrollment, LearnerSetupAdminNotice, LearnerSetupInvite, SchoolMember
from .setup_admin_alerts import ADMIN_GROUP, SUBJECT, send_admin_alert
from .tests import adult, file_rows, minor
from .uploads import confirm, intake, process

PASSWORD = "A-made-up-learner-passphrase-38!"


@override_settings(
    SCHOOLS_PORTAL_ENABLED=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
    SCHOOLS_PORTAL_ORIGIN="https://academy.example.test",
    SCHOOLS_SETUP_LINKS_ENABLED=True,
    SCHOOLS_PORTAL_EMAIL_ENABLED=True,
    SCHOOLS_LEARNER_PAYMENT_GATE=True,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class LearnerSetupTests(TestCase):
    def setUp(self):
        self.school = Institution.objects.create(
            name="Synthetic CET",
            identifier="123456780",
            exam_body="CET",
            province="GP",
            address="Test address",
            admin_name="Office",
            admin_email="office@example.test",
            admin_cell="+27712345678",
            approved_at=timezone.now(),
            exam_body_verified_at=timezone.now(),
        )
        self.uploader = get_user_model().objects.create_user(username="test-office", email="office@example.test")
        SchoolMember.objects.create(
            school=self.school, user=self.uploader, email="office@example.test", verified_at=timezone.now()
        )
        self.storage = InMemoryStorage()
        self.browser = Client(REMOTE_ADDR="192.0.2.33")

    def add(self, *rows):
        job = intake(
            school=self.school, uploader=self.uploader, file=file_rows(*rows), consent=True, storage=self.storage
        )
        self.assertEqual(job.status, "PREVIEW", job.errors)
        with self.captureOnCommitCallbacks(execute=True):
            confirm(job_id=job.pk, confirmer=self.uploader, dispatch=Mock())
        result = process(job.pk, storage=self.storage)
        self.assertEqual(result.status, "SUCCEEDED", result.errors)
        return LearnerEnrollment.objects.filter(upload=job)

    def link(self, learner, *, reissue=False):
        self.assertTrue(send_setup_invite(learner.pk, reissue=reissue))
        (url,) = [line for line in mail.outbox[-1].body.splitlines() if line.startswith("https://")]
        return urlsplit(url)

    def claim(self, path, token, *, consent=True, browser=None):
        return (browser or self.browser).post(
            path,
            {
                "setup_token": token,
                "password": PASSWORD,
                "repeat_password": PASSWORD,
                **({"accept_terms": "on"} if consent else {}),
            },
            secure=True,
        )

    def settle(self, invoice):
        return record_payfast(
            payload={
                "payment_status": "COMPLETE",
                "custom_str1": "amaris-school-v1",
                "amount_gross": str(invoice.total),
                "m_payment_id": str(invoice.pk),
                "pf_payment_id": f"fixture-{invoice.pk}",
            },
            verify=Mock(return_value=True),
        )

    def test_get_never_redeems_and_scan_replay_cannot_create_a_second_account(self):
        learner = self.add(adult()).get()
        url = self.link(learner)
        invite = LearnerSetupInvite.objects.get()
        self.assertNotIn(url.fragment, invite.token_digest)
        self.assertNotIn(PASSWORD, mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ["a@example.test"])
        get = self.browser.get(url.path, secure=True)
        self.assertEqual(get.status_code, 200)
        self.assertEqual(get["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", get["Cache-Control"])
        self.assertNotContains(get, url.fragment)
        invite.refresh_from_db()
        self.assertIsNone(invite.consumed_at)
        self.assertContains(self.claim(url.path, url.fragment), "Password set")
        learner.refresh_from_db()
        invite.refresh_from_db()
        self.assertIsNotNone(invite.consumed_at)
        self.assertTrue(learner.account.check_password(PASSWORD))
        self.assertNotEqual(learner.account.password, PASSWORD)
        self.assertIsNotNone(learner.adult_consent_at)
        self.assertEqual(learner.adult_consent_version, "school-learner-terms-v1")
        self.assertContains(self.claim(url.path, url.fragment), "already used")
        self.assertEqual(get_user_model().objects.filter(username__startswith="learner-").count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_adult_must_accept_terms_and_expired_link_cannot_be_claimed(self):
        learner = self.add(adult()).get()
        url = self.link(learner)
        self.assertContains(self.claim(url.path, url.fragment, consent=False), "Adult learners must accept")
        learner.refresh_from_db()
        self.assertIsNone(learner.account)
        LearnerSetupInvite.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.claim(url.path, url.fragment), "expired")
        learner.refresh_from_db()
        self.assertIsNone(learner.account)

    def test_shared_guardian_receives_two_independent_links_for_siblings(self):
        sibling = ("Sibling", *minor()[1:])
        children = list(self.add(minor(), sibling).order_by("first_name"))
        users = []
        for child in children:
            url = self.link(child)
            self.assertEqual(mail.outbox[-1].to, ["guardian@example.test"])
            self.assertContains(self.claim(url.path, url.fragment, consent=False), "Password set")
            child.refresh_from_db()
            users.append(child.account.username)
            self.assertEqual(child.account.email, "")
            self.assertIsNone(child.adult_consent_at)
        self.assertEqual(len(set(users)), 2)

    def test_changed_contact_invalidates_link_and_reissue_revokes_old_token(self):
        learner = self.add(adult()).get()
        first = self.link(learner)
        self.assertFalse(send_setup_invite(learner.pk))
        LearnerEnrollment.objects.filter(pk=learner.pk).update(learner_email="changed@example.test")
        self.assertContains(self.claim(first.path, first.fragment), "invalid")
        LearnerSetupInvite.objects.update(created_at=timezone.now() - timedelta(minutes=11))
        new = self.link(learner, reissue=True)
        self.assertNotEqual(new.fragment, first.fragment)
        self.assertEqual(mail.outbox[-1].to, ["changed@example.test"])
        self.assertContains(self.claim(first.path, first.fragment), "invalid")
        self.assertContains(self.claim(new.path, new.fragment), "Password set")

    def test_only_verified_and_unexpired_covered_seat_can_sign_in(self):
        learner = self.add(adult()).get()
        invite = self.link(learner)
        self.assertContains(self.claim(invite.path, invite.fragment), "Password set")
        learner.refresh_from_db()
        creds = {"username": learner.account.username, "password": PASSWORD}
        route = reverse("school_portal:learner-login")
        self.assertContains(self.browser.post(route, creds, secure=True), "Could not sign in")
        invoice = issue_invoice(self.school)
        late = self.add(adult(first="Another", email="late@example.test")).get()
        self.settle(invoice)
        self.assertTrue(current_paid_seat(learner))
        self.assertFalse(current_paid_seat(late))
        self.assertEqual(self.browser.post(route, creds, secure=True).status_code, 302)
        email_creds = {**creds, "username": learner.learner_email}
        self.assertEqual(Client().post(route, email_creds, secure=True).status_code, 302)
        self.assertContains(
            self.browser.get(reverse("school_portal:learner-home"), secure=True), "school-funded seat is active"
        )
        self.assertFalse(Client().login(**creds))
        invoice.__class__.objects.filter(pk=invoice.pk).update(coverage_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.browser.get(reverse("school_portal:learner-home"), secure=True).status_code, 302)

    def test_mismatch_and_disabled_feature_never_begin_onboarding(self):
        learner = self.add(adult()).get()
        named = self.link(learner)
        self.assertContains(self.claim(named.path, "X" * 43), "invalid")
        with override_settings(SCHOOLS_SETUP_LINKS_ENABLED=False):
            self.assertFalse(send_setup_invite(learner.pk))
            self.assertEqual(self.browser.get(named.path, secure=True).status_code, 404)

    def test_reissue_route_rejects_other_school(self):
        learner = self.add(adult()).get()
        other = get_user_model().objects.create_user(username="other-school-mail")
        self.browser.force_login(other)
        destination = reverse("school_portal:learner-reissue", args=[self.school.pk, learner.pk])
        self.assertEqual(self.browser.post(destination, secure=True).status_code, 404)

    def alert_admin(self):
        admin = get_user_model().objects.create_superuser(
            username="setup-alert-admin", email="setup-alert-admin@example.test", password=PASSWORD
        )
        admin.groups.add(Group.objects.get_or_create(name=ADMIN_GROUP)[0])
        return admin

    @override_settings(SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED=True)
    def test_setup_admin_alert_requires_successful_use_and_does_not_replay(self):
        admin = self.alert_admin()
        staff = get_user_model().objects.create_user(
            username="ordinary-staff", email="ordinary-staff@example.test", is_staff=True
        )
        staff.groups.add(Group.objects.get(name=ADMIN_GROUP))
        learner = self.add(adult()).get()
        link = self.link(learner)
        invite = LearnerSetupInvite.objects.get(learner=learner)
        self.assertEqual(invite.delivery, LearnerSetupInvite.Delivery.SENT)
        self.assertIsNotNone(invite.smtp_accepted_at)
        self.assertEqual(self.browser.get(link.path, secure=True).status_code, 200)
        self.assertContains(self.claim(link.path, link.fragment, consent=False), "must accept")
        self.assertFalse(LearnerSetupAdminNotice.objects.exists())
        with patch("school_portal.setup_admin_alerts.enqueue_notice") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertContains(self.claim(link.path, link.fragment), "Password set")
            notice = LearnerSetupAdminNotice.objects.get(invite=invite)
            self.assertEqual(notice.admin, admin)
            enqueue.assert_called_once_with(notice.pk)
            with self.captureOnCommitCallbacks(execute=True):
                self.assertContains(self.claim(link.path, link.fragment), "already used")
            enqueue.assert_called_once()
        self.assertTrue(send_admin_alert(notice.pk))
        self.assertFalse(send_admin_alert(notice.pk))
        self.assertEqual(len(mail.outbox), 2)
        message = mail.outbox[-1]
        self.assertEqual(message.subject, SUBJECT)
        self.assertEqual(message.to, [admin.email])
        self.assertIn("Amaris Mathematics Academy", message.alternatives[0].content)
        self.assertIn(reverse("admin:school_portal_learnerenrollment_change", args=[learner.pk]), message.body)
        for secret in (link.fragment, PASSWORD, learner.learner_email):
            self.assertTrue(secret not in message.body and secret not in message.alternatives[0].content)
        notice.refresh_from_db()
        invite.refresh_from_db()
        self.assertEqual(notice.status, LearnerSetupAdminNotice.Status.SENT)
        self.assertIsNotNone(notice.smtp_accepted_at)
        self.assertGreaterEqual(invite.consumed_at, invite.smtp_accepted_at)

    @override_settings(SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED=True)
    def test_setup_admin_alert_is_not_sent_after_group_removal(self):
        admin = self.alert_admin()
        learner = self.add(adult()).get()
        link = self.link(learner)
        with patch("school_portal.setup_admin_alerts.enqueue_notice"), self.captureOnCommitCallbacks(execute=True):
            self.assertContains(self.claim(link.path, link.fragment), "Password set")
        notice = LearnerSetupAdminNotice.objects.get()
        admin.groups.clear()
        self.assertFalse(send_admin_alert(notice.pk))
        notice.refresh_from_db()
        self.assertEqual(notice.status, LearnerSetupAdminNotice.Status.CANCELLED)
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED=True)
    def test_setup_admin_alert_with_uncertain_smtp_outcome_is_not_retried(self):
        self.alert_admin()
        learner = self.add(adult()).get()
        link = self.link(learner)
        with patch("school_portal.setup_admin_alerts.enqueue_notice"), self.captureOnCommitCallbacks(execute=True):
            self.assertContains(self.claim(link.path, link.fragment), "Password set")
        notice = LearnerSetupAdminNotice.objects.get()
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=TimeoutError) as send:
            self.assertFalse(send_admin_alert(notice.pk))
            self.assertFalse(send_admin_alert(notice.pk))
            send.assert_called_once()
        notice.refresh_from_db()
        self.assertEqual(notice.status, LearnerSetupAdminNotice.Status.SENDING)
