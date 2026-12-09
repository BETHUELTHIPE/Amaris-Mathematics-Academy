"""Isolated Django admin HTTP journeys: no external providers, real user data, or payments."""
from datetime import timedelta
from pathlib import Path

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from content import test_tutor_finance as finance_fixture
from content import test_video_requests as video_fixture
from content.models import VideoRequest
from content.services.tutor_finance import refresh_eligible_earnings
from content.tasks import deliver_video_request_notifications
from content.tutor_finance_models import TutorEarning, TutorPaymentProfile, TutorPayout
from content.tutor_finance_tasks import email_tutor_payout_receipt


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="Amaris Mathematics Academy <noreply@example.test>",
)
class StaffVideoHTTPJourney(TestCase):
    setUp = video_fixture.VideoRequestWorkflowTests.setUp
    create_checkout = video_fixture.VideoRequestWorkflowTests.create_checkout
    callback = video_fixture.VideoRequestWorkflowTests.callback
    pay = video_fixture.VideoRequestWorkflowTests.pay
    authenticated_client = video_fixture.VideoRequestWorkflowTests.authenticated_client

    def staff(self, change=False):
        user = get_user_model().objects.create_user(username="video-qa-staff", is_staff=True)
        codenames=["view_videorequest"]
        if change:
            codenames.append("change_videorequest")
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label="content",codename__in=codenames))
        self.client.force_login(user)

    def submit(self, request, *, status, tutor="", external=""):
        url = reverse("admin:content_videorequest_change", args=[request.pk])
        page = self.client.get(url, secure=True)
        self.assertEqual(page.status_code, 200)
        values = {"status": status, "assigned_tutor": tutor, "video_provider": "direct",
                  "video_external_id": external, "video_ready_at_0": "", "video_ready_at_1": "", "_save": "Save"}
        for inline in page.context["inline_admin_formsets"]:
            formset = inline.formset
            for key, val in formset.management_form.initial.items():
                values[f"{formset.prefix}-{key}"] = val
        return self.client.post(url, values, secure=True)

    def test_authorised_staff_assigns_and_publishes_a_paid_order_through_admin_forms(self):
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.assertTrue(self.pay(item).accepted)
        tutor = get_user_model().objects.create_user(username="video-qa-tutor")
        self.staff(change=True)
        self.assertContains(self.client.get(reverse("admin:content_videorequest_changelist"),secure=True),item.ticket_number)

        assigned = self.submit(item,status=VideoRequest.Status.TUTOR_ASSIGNED,tutor=str(tutor.pk))
        self.assertEqual(assigned.status_code,302, getattr(getattr(assigned,"context",None),"get",lambda k:"")("errors"))
        item.refresh_from_db()
        self.assertEqual(item.assigned_tutor_id,tutor.pk)
        self.assertEqual(item.status,VideoRequest.Status.TUTOR_ASSIGNED)

        missing = self.submit(item,status=VideoRequest.Status.READY,tutor=str(tutor.pk))
        self.assertContains(missing,"A ready video request must have a private video reference.")
        item.refresh_from_db()
        self.assertEqual(item.status,VideoRequest.Status.TUTOR_ASSIGNED)
        key = "qa/request-video.mp4"
        video = Path(self.storage_directory.name,key)
        video.parent.mkdir()
        video.write_bytes(b"isolated fixture video")
        delivered = self.submit(item,status=VideoRequest.Status.READY,tutor=str(tutor.pk),external=key)
        self.assertEqual(delivered.status_code,302,getattr(getattr(delivered,"context",None),"get",lambda k:"")("errors"))
        item.refresh_from_db()
        self.assertEqual(item.status,VideoRequest.Status.READY)
        self.assertIsNotNone(item.video_ready_at)
        self.assertGreaterEqual(deliver_video_request_notifications.run(),1)
        item.refresh_from_db()
        self.assertIsNotNone(item.ready_notification_sent_at)
        self.assertEqual(deliver_video_request_notifications.run(),0)
        self.assertTrue(all(key not in m.body for m in mail.outbox))

        download = reverse("video-request-video",args=[item.reference])
        own = self.authenticated_client().get(download,secure=True)
        self.assertEqual(own.status_code,200)
        self.assertEqual(b"".join(own.streaming_content),b"isolated fixture video")
        self.assertEqual(self.authenticated_client(self.other_student).get(download,secure=True).status_code,404)

    def test_unpaid_order_cannot_enter_fulfilment_via_admin(self):
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.staff(change=True)
        response = self.submit(item,status=VideoRequest.Status.READY,external="qa/not-available.mp4")
        self.assertContains(response,"Only server-verified paid requests may enter fulfilment.")
        item.refresh_from_db()
        self.assertEqual(item.status,VideoRequest.Status.PENDING_PAYMENT)

    def test_readonly_staff_cannot_publish_a_paid_order(self):
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.assertTrue(self.pay(item).accepted)
        self.staff()
        url = reverse("admin:content_videorequest_change",args=[item.pk])
        self.assertEqual(self.client.get(url,secure=True).status_code,200)
        self.assertEqual(self.client.post(url,{"status":"ready","video_external_id":"qa/blocked.mp4"},secure=True).status_code,403)
        item.refresh_from_db()
        self.assertEqual(item.status,VideoRequest.Status.QUEUED)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PayoutAdminHTTPJourney(TestCase):
    setUp = finance_fixture.ProductionTutorFinanceTests.setUp
    checkout = finance_fixture.ProductionTutorFinanceTests.checkout

    def test_bank_setup_remains_inactive_and_payout_admin_cannot_mark_paid(self):
        superuser=get_user_model().objects.create_superuser(username="finance-qa-admin")
        self.client.force_login(superuser)
        number="1234567890"
        with override_settings(TUTOR_BANK_FERNET_KEY=Fernet.generate_key().decode()):
            url=reverse("admin:content_tutorpaymentprofile_add")
            self.assertContains(self.client.get(url,secure=True),'name="account_number"')
            result=self.client.post(url,{"tutor":str(self.tutor.pk),"account_holder":"Synthetic Tutor","bank_name":"QA Bank","branch_code":"000000","account_number":number,"is_active":"on","_save":"Save"},secure=True)
            self.assertEqual(result.status_code,302,getattr(getattr(result,"context",None),"get",lambda k:"")("errors"))
        profile=TutorPaymentProfile.objects.get(tutor=self.tutor)
        self.assertNotEqual(profile.encrypted_account_number,number)
        self.assertEqual(profile.account_last_four,"7890")
        self.assertFalse(profile.is_active)
        self.assertIsNone(profile.recipient_verified_at)
        shown=self.client.get(reverse("admin:content_tutorpaymentprofile_change",args=[profile.pk]),secure=True)
        self.assertNotContains(shown,number)

        self.assertTrue(self.checkout().accepted)
        earning=TutorEarning.objects.get()
        earning.payment_verified_at=timezone.now()-timedelta(days=8)
        earning.save(update_fields=("payment_verified_at","updated_at"))
        self.assertEqual(refresh_eligible_earnings(),1)
        payout=TutorPayout.objects.get(earning=earning)
        self.assertEqual(payout.state,TutorPayout.State.AWAITING_PROVIDER)
        change=reverse("admin:content_tutorpayout_change",args=[payout.pk])
        self.assertContains(self.client.get(change,secure=True),"Awaiting payout integration")
        self.assertEqual(self.client.post(change,{"state":"paid","provider_reference":"FAKE-QA-TRANSFER"},secure=True).status_code,403)
        payout.refresh_from_db()
        self.assertEqual(payout.state,TutorPayout.State.AWAITING_PROVIDER)
        self.assertEqual(email_tutor_payout_receipt.run(),0)
        self.assertEqual(len(mail.outbox),0)

        staff=get_user_model().objects.create_user(username="finance-qa-staff",is_staff=True)
        staff.user_permissions.add(Permission.objects.get(content_type__app_label="content",codename="view_tutorpayout"))
        self.client.force_login(staff)
        self.assertEqual(self.client.get(change,secure=True).status_code,403)
