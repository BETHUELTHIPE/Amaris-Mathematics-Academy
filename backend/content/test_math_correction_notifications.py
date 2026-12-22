from datetime import timedelta
from io import StringIO
from smtplib import SMTPConnectError, SMTPServerDisconnected
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from .math_activity_models import MathTutorActivity as Activity
from .math_activity_review import MathActivityReview
from .math_correction_notification_models import MathCorrectionReadyNotice as Notice
from .math_correction_notifications import drain_correction_ready_notices, enqueue_verified_correction
from .math_guardian_models import MathTutorGuardianAuthorization as Guardian
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration as Generation
from .math_tutor_guardians import revoke_contact
from .models import StudentRecord, VideoRequest


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED=True,
    AMARIS_MATH_CORRECTION_ADMIN_EMAIL="authorized-admin@example.test",
    AMARIS_MATH_CLASSROOM_ORIGIN="https://academy.example.test",
    AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED=True,
    AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=True,
)
class CorrectionReadyNoticesTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.student = StudentRecord.objects.create(
            supabase_user_id=uuid4(),
            email="student@example.test",
            first_name="PRIVATE STUDENT",
            last_name="PRIVATE SURNAME",
        )
        VideoRequest.objects.create(
            student=self.student,
            reference="synthetic-paid-source",
            idempotency_key=uuid4().hex,
            programme="caps",
            subject="mathematics",
            level="10",
            topic="synthetic",
            request_type="chapter_topic",
            amount=250,
            status=VideoRequest.Status.QUEUED,
            paid_at=self.now,
            gateway_verified_at=self.now,
            ticket_number="synthetic-ticket",
        )
        reviewer = get_user_model().objects.create_superuser(
            username="fixture-superuser",
            email="fixture-reviewer@example.test",
            password=None,
        )
        self.guardian = Guardian.objects.create(
            student=self.student,
            email="guardian@example.test",
            correction_notices_allowed=True,
            basis=Guardian.Basis.MINOR,
            evidence_ref=uuid4(),
            reviewed_by=reviewer,
            reviewed_at=self.now,
            expires_at=self.now + timedelta(days=3),
        )
        self.source = Asset.objects.create(
            student=self.student,
            kind="source",
            status="ready",
            grade="grade-10",
            topic="SECRET LEARNER TOPIC",
            key="private-student-original-secret",
            mime="image/png",
            byte_count=50,
        )
        self.activity = Activity.objects.create(
            student=self.student,
            photo=self.source,
            submitted_photo=self.source,
            attempt=uuid4(),
            day=self.now.date(),
            slot=1,
            track="caps",
            level="10",
            topic="SECRET ACTIVITY",
            started_at=self.now - timedelta(minutes=5),
            submitted_at=self.now - timedelta(minutes=1),
            deadline_at=self.now + timedelta(minutes=3),
            status="final",
            marked_at=self.now,
            earned_marks=3,
            possible_marks=5,
            rubric={"answer": "NEVER DISCLOSE FIXTURE RUBRIC"},
        )
        proof = {"stage": "ready", "verified_at": self.now, "verification_digest": "a" * 64}
        self.quality_migration_present = {"stage", "verified_at", "verification_digest"}.issubset(
            {field.name for field in Generation._meta.fields},
        )
        if not self.quality_migration_present:
            # The notifications leaf is independently testable before the
            # renderer's sibling migration is integrated. Only its final
            # verification proof is supplied by a fixture in that branch.
            self.mock_proof = dict(proof)
            for key in proof:
                patcher = patch.object(Generation, key, property(lambda _, k=key: self.mock_proof[k]), create=True)
                patcher.start()
                self.addCleanup(patcher.stop)
            proof = {}
        self.generation = Generation.objects.create(
            student=self.student,
            activity=self.activity,
            day=self.now.date(),
            slot=1,
            attempt=uuid4(),
            solution_hash="b" * 64,
            expires_at=self.now + timedelta(hours=1),
            **proof,
        )
        self.video = Asset.objects.create(
            student=self.student,
            generation=self.generation,
            source=self.source,
            kind="lesson",
            status="ready",
            grade="grade-10",
            topic="SECRET CORRECTION TOPIC",
            key="private-student-correction-secret",
            mime="video/mp4",
            byte_count=60,
        )
        mail.get_connection()
        mail.outbox.clear()

    def test_atomic_batch_after_commit_and_separate_private_letterhead(self):
        with patch("content.math_correction_notifications._submit") as submit:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                self.assertEqual(enqueue_verified_correction(self.video.pk), 3)
                self.assertEqual(enqueue_verified_correction(self.video.pk), 0)
                self.assertEqual(Notice.objects.count(), 3)
                self.assertFalse(submit.called)
            self.assertEqual(len(callbacks), 1)
            submit.assert_called_once_with(self.video.pk)
        self.assertEqual(drain_correction_ready_notices(asset_id=self.video.pk), 3)
        self.assertEqual(drain_correction_ready_notices(asset_id=self.video.pk), 0)
        self.assertEqual(
            {tuple(m.to) for m in mail.outbox},
            {
                ("student@example.test",),
                ("guardian@example.test",),
                ("authorized-admin@example.test",),
            },
        )
        self.assertEqual(len({m.extra_headers["Message-ID"] for m in mail.outbox}), 3)
        for msg in mail.outbox:
            self.assertFalse(msg.cc or msg.bcc or msg.attachments)
            self.assertIn("Amaris", msg.body)
            self.assertEqual(msg.alternatives[0][1], "text/html")
            rendered = msg.subject + msg.body + msg.alternatives[0][0]
            for secret in (
                self.source.key,
                self.video.key,
                self.video.topic,
                self.student.first_name,
                str(self.activity.pk),
                str(self.video.pk),
                self.activity.rubric["answer"],
            ):
                self.assertNotIn(secret, rendered)
            self.assertNotIn("s3.amazonaws.com", rendered)
        self.assertEqual(Notice.objects.filter(state=Notice.State.SENT).count(), 3)
        self.assertTrue(all(len(n.recipient_fingerprint) == 64 for n in Notice.objects.all()))

    def test_notified_only_for_verified_linked_asset_and_paid_student(self):
        if self.quality_migration_present:
            Generation.objects.filter(pk=self.generation.pk).update(
                stage="failed", verified_at=None, verification_digest=""
            )
        else:
            self.mock_proof["verified_at"] = None
        self.assertEqual(enqueue_verified_correction(self.video.pk), 0)
        if self.quality_migration_present:
            Generation.objects.filter(pk=self.generation.pk).update(
                stage="ready", verified_at=self.now, verification_digest="a" * 64
            )
        else:
            self.mock_proof["verified_at"] = self.now
        Asset.objects.filter(pk=self.video.pk).update(source=None)
        self.assertEqual(enqueue_verified_correction(self.video.pk), 0)
        Asset.objects.filter(pk=self.video.pk).update(source=self.source)
        VideoRequest.objects.filter(student=self.student).update(gateway_verified_at=None)
        self.assertEqual(enqueue_verified_correction(self.video.pk), 0)
        self.assertFalse(Notice.objects.exists())

    def test_withholds_only_unapproved_guardian_and_never_retargets(self):
        Guardian.objects.filter(pk=self.guardian.pk).update(correction_notices_allowed=False)
        self.assertEqual(enqueue_verified_correction(self.video.pk), 2)
        record = Notice.objects.get(audience=Notice.Audience.GUARDIAN)
        self.assertEqual(
            (record.state, record.reason, record.recipient_fingerprint),
            (Notice.State.WITHHELD, "guardian_not_authorized", ""),
        )
        Guardian.objects.filter(pk=self.guardian.pk).update(correction_notices_allowed=True)
        self.assertEqual(enqueue_verified_correction(self.video.pk), 0)
        self.assertEqual(drain_correction_ready_notices(), 2)
        self.assertNotIn(["guardian@example.test"], [m.to for m in mail.outbox])

    def test_revocation_and_recipient_change_before_dispatch_withhold(self):
        self.assertEqual(enqueue_verified_correction(self.video.pk), 3)
        revoke_contact(self.student.pk)
        StudentRecord.objects.filter(pk=self.student.pk).update(email="new-address@example.test")
        self.assertEqual(drain_correction_ready_notices(), 1)
        self.assertEqual([m.to for m in mail.outbox], [["authorized-admin@example.test"]])
        self.assertEqual(Notice.objects.get(audience=Notice.Audience.STUDENT).reason, "recipient_changed")
        self.assertEqual(Notice.objects.get(audience=Notice.Audience.GUARDIAN).reason, "guardian_not_authorized")

    def test_pending_mark_review_suppresses_all_unsent_notices(self):
        self.assertEqual(enqueue_verified_correction(self.video.pk), 3)
        MathActivityReview.objects.create(activity=self.activity, reason="Fixture mark dispute")
        self.assertEqual(drain_correction_ready_notices(), 0)
        self.assertEqual(Notice.objects.filter(state=Notice.State.WITHHELD).count(), 3)

    def test_explicit_connect_error_can_retry_but_ambiguous_smtp_is_never_retried(self):
        self.assertEqual(enqueue_verified_correction(self.video.pk), 3)
        outcomes = [
            SMTPConnectError(421, "fixture unavailable"),
            SMTPServerDisconnected("fixture disconnected after submission"),
            1,
        ]
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=outcomes) as smtp:
            self.assertEqual(drain_correction_ready_notices(), 1)
            self.assertEqual(smtp.call_count, 3)
        self.assertEqual(Notice.objects.filter(state=Notice.State.UNCERTAIN).count(), 1)
        self.assertEqual(Notice.objects.filter(state=Notice.State.PENDING, reason="connect_retry").count(), 1)
        Notice.objects.filter(state=Notice.State.PENDING).update(available_at=self.now)
        self.assertEqual(drain_correction_ready_notices(), 1)
        self.assertEqual(drain_correction_ready_notices(), 0)
        self.assertEqual(Notice.objects.filter(state=Notice.State.SENT).count(), 2)

    def test_no_messages_when_transaction_rolls_back(self):
        with patch("content.math_correction_notifications._submit") as submit:
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaises(ValueError), transaction.atomic():
                    self.assertEqual(enqueue_verified_correction(self.video.pk), 3)
                    raise ValueError("simulates renderer transaction rollback")
            self.assertFalse(Notice.objects.exists())
            submit.assert_not_called()

    @override_settings(AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED=False)
    def test_default_off_and_explicit_operator_command_guard(self):
        self.assertEqual(enqueue_verified_correction(self.video.pk), 0)
        self.assertEqual(drain_correction_ready_notices(), 0)
        with self.assertRaises(CommandError):
            call_command("deliver_math_correction_ready_notices", stdout=StringIO())

    @override_settings(AMARIS_MATH_CORRECTION_ADMIN_EMAIL="student@example.test")
    def test_same_mailbox_does_not_receive_two_notices(self):
        self.assertEqual(enqueue_verified_correction(self.video.pk), 2)
        self.assertEqual(drain_correction_ready_notices(), 2)
        self.assertEqual(Notice.objects.get(audience=Notice.Audience.ADMIN).reason, "duplicate_mailbox")
