from datetime import timedelta
from decimal import Decimal
from unittest import mock
from uuid import uuid4

from botocore.exceptions import ReadTimeoutError
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.utils import timezone

from content.authentication import SupabaseStudentAuthentication
from content.models import (
    BookingSmsDelivery,
    LiveClassBooking,
    StudentRecord,
    TutorAvailabilitySlot,
    TutorBookingSmsContact,
)
from content.services.booking_sms import normalize_mobile
from content.services.live_classes import process_live_class_notification, process_paystack_live_class_payment
from content.tasks import deliver_booking_sms


@override_settings(
    BOOKING_SMS_ENABLED=True,
    BOOKING_SMS_REGION="eu-north-1",
    BOOKING_SMS_ORIGINATION_NUMBER="+27719999999",
    BOOKING_ADMIN_SMS_NUMBER="+27719876543",
)
class BookingSmsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tutor = get_user_model().objects.create_user(username="sms-tutor", email="sms.tutor@example.test")
        cls.tutor.groups.add(Group.objects.create(name="Tutors"))
        cls.student = StudentRecord.objects.create(
            supabase_user_id=uuid4(),
            email="sms.student@example.test",
            first_name="Test",
            last_name="Learner",
            mobile="072 345 6789",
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
    def test_verified_payfast_booking_notifies_each_recipient_once(self, _mode, aws):
        booking = self.booking()
        self.assertEqual(deliver_booking_sms.run(), 0)
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertTrue(self.receive_payfast(booking).duplicate)
        expected = {
            BookingSmsDelivery.Recipient.STUDENT: ("+27723456789", "Student Dashboard"),
            BookingSmsDelivery.Recipient.TUTOR: ("+27712345678", "Tutor Dashboard"),
            BookingSmsDelivery.Recipient.ADMIN: ("+27719876543", "Django Admin"),
        }
        deliveries = BookingSmsDelivery.objects.filter(booking=booking)
        self.assertCountEqual(deliveries.values_list("recipient", flat=True), expected)

        sns = aws.return_value
        sns.publish.side_effect = lambda **request: {"MessageId": f"id-{request['PhoneNumber']}"}
        self.assertEqual(deliver_booking_sms.run(), 3)
        self.assertEqual(deliver_booking_sms.run(), 0)
        aws.assert_called_once()
        self.assertEqual(aws.call_args.args, ("sns",))
        self.assertEqual(aws.call_args.kwargs["region_name"], "eu-north-1")
        self.assertEqual(aws.call_args.kwargs["config"].retries, {"total_max_attempts": 1})
        self.assertEqual(sns.publish.call_count, 3)
        by_phone = {call.kwargs["PhoneNumber"]: call.kwargs for call in sns.publish.call_args_list}
        for delivery in deliveries:
            destination, dashboard = expected[delivery.recipient]
            payload = by_phone[destination]
            attributes = payload["MessageAttributes"]
            self.assertEqual(attributes["AWS.SNS.SMS.SMSType"]["StringValue"], "Transactional")
            self.assertEqual(attributes["AWS.MM.SMS.OriginationNumber"]["StringValue"], "+27719999999")
            for text in (dashboard, "SAST", "(2h)", "Grade 12", "Trigonometry", booking.reference):
                self.assertIn(text, payload["Message"])
            self.assertNotIn(self.student.email, payload["Message"])
            self.assertNotIn(self.slot.zoom_join_url, payload["Message"])
            self.assertEqual(delivery.status, BookingSmsDelivery.Status.ACCEPTED)
            self.assertEqual(delivery.sns_message_id, f"id-{destination}")

    @mock.patch("content.services.booking_sms._sns")
    def test_paystack_timeout_for_one_recipient_does_not_block_or_repeat_others(self, client):
        booking = self.booking(LiveClassBooking.PaymentProvider.PAYSTACK, "live")
        with (
            mock.patch("content.services.live_classes.paystack.mode", return_value="live"),
            mock.patch("content.services.live_classes.paystack.verified_payment", return_value=(50000, "sns-test")),
        ):
            self.assertEqual(process_paystack_live_class_payment(booking.reference), LiveClassBooking.Status.CONFIRMED)
            self.assertEqual(process_paystack_live_class_payment(booking.reference), LiveClassBooking.Status.CONFIRMED)

        def publish(*, PhoneNumber, **_):
            if PhoneNumber == "+27712345678":
                raise ReadTimeoutError(endpoint_url="https://sns.example.test")
            return {"MessageId": "sms-test"}

        client.return_value.publish.side_effect = publish
        self.assertEqual(deliver_booking_sms.run(), 2)
        self.assertEqual(deliver_booking_sms.run(), 0)
        self.assertEqual(client.return_value.publish.call_count, 3)
        statuses = dict(BookingSmsDelivery.objects.filter(booking=booking).values_list("recipient", "status"))
        self.assertEqual(
            statuses,
            {
                BookingSmsDelivery.Recipient.STUDENT: BookingSmsDelivery.Status.ACCEPTED,
                BookingSmsDelivery.Recipient.TUTOR: BookingSmsDelivery.Status.REVIEW,
                BookingSmsDelivery.Recipient.ADMIN: BookingSmsDelivery.Status.ACCEPTED,
            },
        )

    @mock.patch("content.services.live_classes._payfast_mode", return_value="sandbox")
    def test_payfast_sandbox_does_not_queue_sms(self, _mode):
        booking = self.booking()
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertFalse(BookingSmsDelivery.objects.filter(booking=booking).exists())

    def test_paystack_test_payments_do_not_queue_sms(self):
        booking = self.booking(LiveClassBooking.PaymentProvider.PAYSTACK, "test")
        with (
            mock.patch("content.services.live_classes.paystack.mode", return_value="test"),
            mock.patch("content.services.live_classes.paystack.verified_payment", return_value=(50000, "sns-test")),
        ):
            self.assertEqual(process_paystack_live_class_payment(booking.reference), LiveClassBooking.Status.CONFIRMED)
        self.assertFalse(BookingSmsDelivery.objects.filter(booking=booking).exists())

    @override_settings(BOOKING_ADMIN_SMS_NUMBER="")
    @mock.patch("content.services.booking_sms._sns")
    @mock.patch("content.services.live_classes._payfast_mode", return_value="live")
    def test_missing_admin_and_disabled_tutor_numbers_do_not_fall_back_to_sender(self, _mode, client):
        booking = self.booking()
        TutorBookingSmsContact.objects.filter(pk=self.contact.pk).update(enabled=False)
        self.assertTrue(self.receive_payfast(booking).accepted)
        client.return_value.publish.return_value = {"MessageId": "sms-test"}
        self.assertEqual(deliver_booking_sms.run(), 1)
        client.return_value.publish.assert_called_once()
        self.assertEqual(client.return_value.publish.call_args.kwargs["PhoneNumber"], "+27723456789")
        skipped = BookingSmsDelivery.objects.filter(booking=booking, status=BookingSmsDelivery.Status.SKIPPED)
        self.assertCountEqual(skipped.values_list("recipient", flat=True), ("tutor", "admin"))
        self.assertEqual(set(skipped.values_list("last_error_code", flat=True)), {"recipient_mobile_not_configured"})

    @mock.patch("content.services.booking_sms._sns")
    @mock.patch("content.services.live_classes._payfast_mode", return_value="live")
    def test_student_without_valid_mobile_does_not_block_tutor_or_admin(self, _mode, client):
        booking = self.booking()
        StudentRecord.objects.filter(pk=self.student.pk).update(mobile="")
        self.assertTrue(self.receive_payfast(booking).accepted)
        client.return_value.publish.return_value = {"MessageId": "sms-test"}
        self.assertEqual(deliver_booking_sms.run(), 2)
        self.assertCountEqual(
            [call.kwargs["PhoneNumber"] for call in client.return_value.publish.call_args_list],
            ("+27712345678", "+27719876543"),
        )
        student_sms = BookingSmsDelivery.objects.get(booking=booking, recipient="student")
        self.assertEqual(student_sms.status, BookingSmsDelivery.Status.SKIPPED)

    @override_settings(BOOKING_SMS_ENABLED=False)
    @mock.patch("content.services.live_classes._payfast_mode", return_value="live")
    def test_feature_disabled_does_not_queue_sms(self, _mode):
        booking = self.booking()
        self.assertTrue(self.receive_payfast(booking).accepted)
        self.assertFalse(BookingSmsDelivery.objects.filter(booking=booking).exists())

    def test_normalizes_south_african_tutor_numbers(self):
        self.assertEqual(normalize_mobile("(071) 234-5678"), "+27712345678")
        self.assertEqual(normalize_mobile("0027 71 234 5678"), "+27712345678")
        self.assertEqual(normalize_mobile("+44 7700 900123"), "")
        self.assertEqual(normalize_mobile("086"), "")

    def test_authenticated_student_registration_fills_missing_mobile_without_replacing_saved_contact(self):
        payload = {"user_metadata": {"mobile": "073 222 3333"}}
        StudentRecord.objects.filter(pk=self.student.pk).update(mobile="")
        synced = SupabaseStudentAuthentication._get_or_create_student(
            payload,
            str(self.student.supabase_user_id),
            self.student.email,
        )
        self.assertEqual(synced.mobile, "+27732223333")
        payload["user_metadata"]["mobile"] = "074 444 5555"
        synced = SupabaseStudentAuthentication._get_or_create_student(
            payload,
            str(self.student.supabase_user_id),
            self.student.email,
        )
        self.assertEqual(synced.mobile, "+27732223333")
