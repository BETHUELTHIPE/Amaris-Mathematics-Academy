from datetime import timedelta
from decimal import Decimal
from unittest import mock
from uuid import uuid4

from botocore.exceptions import ReadTimeoutError
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.utils import timezone

from content.models import (
    LiveClassBooking,
    StudentRecord,
    TutorAvailabilitySlot,
    TutorBookingSms,
    TutorBookingSmsContact,
)
from content.services.booking_sms import normalize_mobile
from content.services.live_classes import process_live_class_notification, process_paystack_live_class_payment
from content.tasks import deliver_tutor_booking_sms


@override_settings(
    TUTOR_BOOKING_SMS_ENABLED=True,
    TUTOR_BOOKING_SMS_REGION="eu-north-1",
    TUTOR_BOOKING_SMS_ORIGINATION_NUMBER="+27719999999",
)
class TutorBookingSmsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tutor = get_user_model().objects.create_user(username="sms-tutor", email="sms.tutor@example.test")
        cls.tutor.groups.add(Group.objects.create(name="Tutors"))
        cls.student = StudentRecord.objects.create(
            supabase_user_id=uuid4(), email="sms.student@example.test", first_name="Test", last_name="Learner"
        )
        starts = timezone.now() + timedelta(days=2)
        cls.slot = TutorAvailabilitySlot.objects.create(
            tutor=cls.tutor,
            programme=TutorAvailabilitySlot.Programme.CAPS,
            subject=TutorAvailabilitySlot.Subject.MATHEMATICS,
            level="Grade 12",
            starts_at=starts,
            ends_at=starts + timedelta(hours=2),
            zoom_join_url="https://zoom.example.test/j/booking",
        )
        cls.contact = TutorBookingSmsContact.objects.create(tutor=cls.tutor, mobile="071 234 5678", enabled=True)

    def booking(self, provider=LiveClassBooking.PaymentProvider.PAYFAST, paystack_mode=""):
        return LiveClassBooking.objects.create(
            reference="AMARIS-SMS-FIXTURE",
            idempotency_key="sms-fixture-key",
            student=self.student,
            slot=self.slot,
            programme=self.slot.programme,
            subject=self.slot.subject,
            level=self.slot.level,
            topic="Trigonometry",
            amount=Decimal("500.00"),
            payment_provider=provider,
            paystack_mode=paystack_mode,
        )

    def receive_payfast(self, booking):
        return process_live_class_notification(
            {
                "m_payment_id": booking.reference,
                "pf_payment_id": "sms-payfast-event",
                "payment_status": "COMPLETE",
                "amount_gross": "500.00",
                "custom_str1": str(self.student.supabase_user_id),
                "custom_str2": booking.reference,
            },
            gateway=mock.Mock(),
        )

    @mock.patch("content.services.booking_sms.boto3.client")
    @mock.patch("content.services.live_classes._payfast_mode", return_value="live")
    def test_payfast_confirmation_and_task_replay_publish_once(self, _mode, aws):
        booking = self.booking()
        self.assertEqual(deliver_tutor_booking_sms.run(), 0)
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertTrue(self.receive_payfast(booking).duplicate)
        self.assertEqual(TutorBookingSms.objects.filter(booking=booking).count(), 1)

        sns = aws.return_value
        sns.publish.return_value = {"MessageId": "sns-accepted-fixture"}
        self.assertEqual(deliver_tutor_booking_sms.run(), 1)
        self.assertEqual(deliver_tutor_booking_sms.run(), 0)
        aws.assert_called_once()
        self.assertEqual(aws.call_args.args, ("sns",))
        self.assertEqual(aws.call_args.kwargs["region_name"], "eu-north-1")
        self.assertEqual(aws.call_args.kwargs["config"].retries, {"total_max_attempts": 1})
        sns.publish.assert_called_once()
        payload = sns.publish.call_args.kwargs
        self.assertEqual(payload["PhoneNumber"], "+27712345678")
        self.assertEqual(payload["MessageAttributes"]["AWS.SNS.SMS.SMSType"]["StringValue"], "Transactional")
        self.assertEqual(payload["MessageAttributes"]["AWS.MM.SMS.OriginationNumber"]["StringValue"], "+27719999999")
        for text in ("SAST", "(2h)", "Grade 12", "Trigonometry", booking.reference):
            self.assertIn(text, payload["Message"])
        self.assertNotIn(self.student.email, payload["Message"])
        self.assertNotIn(self.slot.zoom_join_url, payload["Message"])
        delivery = TutorBookingSms.objects.get(booking=booking)
        self.assertEqual(delivery.status, TutorBookingSms.Status.ACCEPTED)
        self.assertEqual(delivery.sns_message_id, "sns-accepted-fixture")

    @mock.patch("content.services.booking_sms._sns")
    def test_live_paystack_timeout_requires_review_and_does_not_send_again(self, client):
        booking = self.booking(LiveClassBooking.PaymentProvider.PAYSTACK, "live")
        with (
            mock.patch("content.services.live_classes.paystack.mode", return_value="live"),
            mock.patch("content.services.live_classes.paystack.verified_payment", return_value=(50000, "sns-test")),
        ):
            self.assertEqual(process_paystack_live_class_payment(booking.reference), LiveClassBooking.Status.CONFIRMED)
            self.assertEqual(process_paystack_live_class_payment(booking.reference), LiveClassBooking.Status.CONFIRMED)
        client.return_value.publish.side_effect = ReadTimeoutError(endpoint_url="https://sns.example.test")
        self.assertEqual(deliver_tutor_booking_sms.run(), 0)
        self.assertEqual(deliver_tutor_booking_sms.run(), 0)
        client.return_value.publish.assert_called_once()
        self.assertEqual(TutorBookingSms.objects.get(booking=booking).status, TutorBookingSms.Status.REVIEW)

    @mock.patch("content.services.live_classes._payfast_mode", return_value="sandbox")
    def test_payfast_sandbox_does_not_queue_sms(self, _mode):
        booking = self.booking()
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertFalse(TutorBookingSms.objects.filter(booking=booking).exists())

    def test_paystack_test_payments_do_not_queue_sms(self):
        booking = self.booking(LiveClassBooking.PaymentProvider.PAYSTACK, "test")
        with (
            mock.patch("content.services.live_classes.paystack.mode", return_value="test"),
            mock.patch("content.services.live_classes.paystack.verified_payment", return_value=(50000, "sns-test")),
        ):
            self.assertEqual(process_paystack_live_class_payment(booking.reference), LiveClassBooking.Status.CONFIRMED)
        self.assertFalse(TutorBookingSms.objects.filter(booking=booking).exists())

    @mock.patch("content.services.booking_sms._sns")
    @mock.patch("content.services.live_classes._payfast_mode", return_value="live")
    def test_disabled_contact_never_uses_another_recipient(self, _mode, client):
        booking = self.booking()
        TutorBookingSmsContact.objects.filter(pk=self.contact.pk).update(enabled=False)
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertEqual(deliver_tutor_booking_sms.run(), 0)
        client.return_value.publish.assert_not_called()
        self.assertEqual(TutorBookingSms.objects.get(booking=booking).last_error_code, "tutor_mobile_not_configured")

    @override_settings(TUTOR_BOOKING_SMS_ENABLED=False)
    @mock.patch("content.services.live_classes._payfast_mode", return_value="live")
    def test_feature_disabled_does_not_queue_sms(self, _mode):
        booking = self.booking()
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertFalse(TutorBookingSms.objects.filter(booking=booking).exists())

    def test_normalizes_south_african_tutor_numbers(self):
        self.assertEqual(normalize_mobile("(071) 234-5678"), "+27712345678")
        self.assertEqual(normalize_mobile("0027 71 234 5678"), "+27712345678")
        self.assertEqual(normalize_mobile("+44 7700 900123"), "")
        self.assertEqual(normalize_mobile("086"), "")
