"""Monthly tutor reports: every rand counted once, one email each, and nobody sees another tutor's figures."""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentAuthentication
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.services.tutor_finance import record_live_class_sale
from content.services.tutor_monthly_reports import create_due_reports, report_figures, report_pdf
from content.tutor_finance_models import TutorContract, TutorEarning, TutorMonthlyReport, TutorPayout
from content.tutor_finance_tasks import deliver_tutor_monthly_reports

SAST = ZoneInfo("Africa/Johannesburg")
DECEMBER, JANUARY, FEBRUARY = date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)
State = TutorEarning.State


def at(year, month, day, hour=12, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=SAST)


class TutorFixture(TestCase):
    def setUp(self):
        self.group = Group.objects.get_or_create(name="Tutors")[0]
        self.tutor = self.make_tutor("thandi")
        self.contract = TutorContract.objects.create(
            tutor=self.tutor,
            service="live_class",
            tutor_percent=Decimal("60.00"),
            effective_from=at(2026, 11, 1),
            contract_reference="SIGNED-1",
        )

    def make_tutor(self, name, joined=None):
        user = get_user_model().objects.create_user(name, email=f"{name}@example.test", first_name=name.title())
        user.groups.add(self.group)
        get_user_model().objects.filter(pk=user.pk).update(date_joined=joined or at(2026, 11, 1))
        return user

    def earn(self, reference, added, amount="60.00", *, tutor=None, **changes):
        earning = TutorEarning.objects.create(
            tutor=tutor or self.tutor,
            contract=self.contract,
            service="live_class",
            source_reference=reference,
            service_label=f"Online class · {reference}",
            gross=Decimal("100.00"),
            tutor_percent=Decimal("60.00"),
            tutor_amount=Decimal(amount),
            academy_amount=Decimal("100.00") - Decimal(amount),
            payment_verified_at=added,
        )
        TutorEarning.objects.filter(pk=earning.pk).update(**{"created_at": added, "updated_at": added, **changes})
        return earning

    def pay(self, earning, settled, recorded):
        TutorPayout.objects.create(
            earning=earning,
            state=TutorPayout.State.PAID,
            provider_name=TutorPayout.MANUAL_PROVIDER,
            provider_reference=f"EFT-{earning.pk:06}",
            confirmed_at=settled,
            recorded_at=recorded,
        )
        TutorEarning.objects.filter(pk=earning.pk).update(state=State.PAID)

    def book(self, reference, starts, status):
        student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email=f"{reference}@example.test",
            first_name="PrivateStudent",
            last_name="Confidential",
        )
        slot = TutorAvailabilitySlot(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=starts,
            ends_at=starts + timedelta(hours=2),
            zoom_join_url="https://zoom.us/j/123456789",
        )
        TutorAvailabilitySlot.objects.bulk_create([slot])
        return LiveClassBooking.objects.create(
            reference=reference,
            idempotency_key=reference,
            student=student,
            slot=slot,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Algebra",
            amount=Decimal("100.00"),
            status=status,
            gateway_verified_at=starts - timedelta(days=1),
            paid_at=starts - timedelta(days=1),
        )


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class TutorMonthlyReportTests(TutorFixture):
    def totals(self, month):
        figures = report_figures(self.tutor, month)
        return {key: figures[key] for key in ("opening", "earned", "reversed", "paid", "closing")}

    def test_every_rand_is_counted_once_and_balances_carry_over(self):
        # Paid in December but only settled and typed in during January, with a December bank date.
        backdated = self.earn("A", at(2026, 12, 5), "60.00", eligible_at=at(2026, 12, 12))
        self.pay(backdated, at(2026, 12, 30), at(2027, 1, 4))
        # Sold in December, refunded in January.
        self.earn("B", at(2026, 12, 20), "50.00", state=State.REVERSED, updated_at=at(2027, 1, 10))
        # Sold and refunded inside December: in no total.
        self.earn("C", at(2026, 12, 21), "40.00", state=State.REVERSED, updated_at=at(2026, 12, 22))
        # Student paid in December, but the earning was only added in January.
        self.earn("D", at(2027, 1, 6), "30.00", payment_verified_at=at(2026, 12, 28))

        self.assertEqual(
            self.totals(DECEMBER),
            {"opening": "0.00", "earned": "110.00", "reversed": "0.00", "paid": "0.00", "closing": "110.00"},
        )
        self.assertEqual(
            self.totals(JANUARY),
            {"opening": "110.00", "earned": "30.00", "reversed": "50.00", "paid": "60.00", "closing": "30.00"},
        )
        self.assertEqual(self.totals(FEBRUARY)["opening"], "30.00")
        december = report_figures(self.tutor, DECEMBER)
        self.assertEqual((december["ready"], december["held"]), ("60.00", "50.00"))

    def test_months_change_at_midnight_in_south_africa(self):
        self.earn("LAST", at(2026, 12, 31, 23, 59))
        self.earn("FIRST", at(2027, 1, 1, 0, 0), "10.00")
        self.assertEqual(self.totals(DECEMBER)["earned"], "60.00")
        self.assertEqual(self.totals(JANUARY)["earned"], "10.00")

    def test_classes_are_counted_and_gaps_are_named(self):
        self.book("LC-1", at(2026, 12, 8), LiveClassBooking.Status.COMPLETED)
        self.book("LC-2", at(2026, 12, 9), LiveClassBooking.Status.COMPLETED)
        self.book("LC-3", at(2026, 12, 10), LiveClassBooking.Status.CONFIRMED)
        self.earn("LC-1", at(2026, 12, 7))
        figures = report_figures(self.tutor, DECEMBER)
        self.assertEqual((figures["classes_taught"], figures["hours_taught"]), (2, "4"))
        self.assertEqual((figures["classes_to_confirm"], figures["classes_without_earnings"]), (1, 1))
        self.assertNotIn("PrivateStudent", str(figures))

    def test_reports_wait_for_the_first_of_the_month(self):
        self.assertEqual(create_due_reports(at(2026, 12, 31, 23)), 0)
        self.assertEqual(create_due_reports(at(2027, 1, 1, 7, 59)), 0)
        self.assertEqual(create_due_reports(at(2027, 1, 1, 8)), 1)
        self.assertEqual(create_due_reports(at(2027, 1, 1, 9)), 0)

    def test_a_month_missed_while_the_jobs_were_off_is_caught_up(self):
        self.assertEqual(create_due_reports(at(2027, 2, 3)), 2)
        self.assertEqual(set(TutorMonthlyReport.objects.values_list("month", flat=True)), {DECEMBER, JANUARY})
        # A tutor added later starts with the latest month, not with old ones.
        self.make_tutor("late")
        self.assertEqual(create_due_reports(at(2027, 2, 4)), 1)

    def test_who_gets_a_report(self):
        self.make_tutor("new", joined=at(2027, 1, 1, 9))
        left_unpaid = self.make_tutor("left")
        left_unpaid.groups.clear()
        self.earn("OWED", at(2026, 12, 3), tutor=left_unpaid)
        self.make_tutor("gone").groups.clear()
        get_user_model().objects.filter(pk=self.make_tutor("disabled").pk).update(is_active=False)
        create_due_reports(at(2027, 1, 2))
        self.assertEqual(set(TutorMonthlyReport.objects.values_list("tutor__username", flat=True)), {"thandi", "left"})

    def test_each_tutor_is_emailed_once_and_a_failure_does_not_block_the_rest(self):
        other = self.make_tutor("sipho")
        self.earn("A", at(2026, 12, 5))
        create_due_reports(at(2027, 1, 2))
        from content import tutor_finance_tasks

        real = tutor_finance_tasks.send_report

        def flaky(report):
            if report.tutor_id == self.tutor.pk:
                raise ConnectionRefusedError
            real(report)

        with patch.object(tutor_finance_tasks, "create_due_reports"):
            with patch.object(tutor_finance_tasks, "send_report", flaky), self.assertRaises(OSError):
                deliver_tutor_monthly_reports()
            self.assertEqual([message.to for message in mail.outbox], [[other.email]])
            self.assertEqual(TutorMonthlyReport.objects.get(tutor=self.tutor).last_error, "ConnectionRefusedError")
            self.assertEqual(deliver_tutor_monthly_reports(), 1)
            self.assertEqual(deliver_tutor_monthly_reports(), 0)

        self.assertEqual(len(mail.outbox), 2)
        message = mail.outbox[1]
        self.assertEqual(message.to, [self.tutor.email])
        self.assertIn("December 2026", message.subject)
        self.assertIn("Earned this month: R\u00a060.00", message.body)
        name, content, kind = message.attachments[0]
        self.assertEqual((name, kind), ("Amaris-tutor-report-2026-12.pdf", "application/pdf"))
        self.assertTrue(content.startswith(b"%PDF"))
        report = TutorMonthlyReport.objects.get(tutor=self.tutor)
        self.assertEqual((report.emailed_to, report.last_error), (self.tutor.email, ""))

    def test_a_kept_report_does_not_change_later(self):
        earning = self.earn("A", at(2026, 12, 5))
        create_due_reports(at(2027, 1, 2))
        TutorEarning.objects.filter(pk=earning.pk).update(state=State.REVERSED, updated_at=at(2026, 12, 6))
        create_due_reports(at(2027, 1, 3))
        self.assertEqual(TutorMonthlyReport.objects.get().figures["earned"], "60.00")

    def test_pdf_handles_an_empty_month_and_a_long_one(self):
        create_due_reports(at(2027, 1, 2))
        report = TutorMonthlyReport.objects.get()
        self.assertTrue(report_pdf(report).startswith(b"%PDF"))
        for number in range(120):
            self.earn(f"LONG-{number} <b>&", at(2026, 12, 5))
        report.figures = report_figures(self.tutor, DECEMBER)
        self.assertTrue(report_pdf(report).startswith(b"%PDF"))

    def get_as(self, tutor, url):
        payload = {"id": str(uuid.uuid4()), "email": tutor.email, "email_confirmed_at": "2026-10-01T12:00:00Z"}
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return APIClient().get(url, secure=True, HTTP_AUTHORIZATION="Bearer synthetic")

    def test_a_tutor_reads_only_their_own_reports(self):
        other = self.make_tutor("sipho")
        self.earn("A", at(2026, 12, 5))
        create_due_reports(at(2027, 1, 2))
        mine = TutorMonthlyReport.objects.get(tutor=self.tutor)
        listing, download = reverse("tutor-monthly-reports"), reverse("tutor-monthly-report-download", args=[mine.pk])

        rows = self.get_as(self.tutor, listing)
        self.assertEqual(
            [(row["id"], row["month"], row["earned"]) for row in rows.data], [(mine.pk, "2026-12-01", "60.00")]
        )
        self.assertIn("no-store", rows["Cache-Control"])
        self.assertNotIn(mine.pk, [row["id"] for row in self.get_as(other, listing).data])
        pdf = self.get_as(self.tutor, download)
        self.assertEqual((pdf.status_code, pdf["Content-Type"]), (200, "application/pdf"))
        self.assertEqual(self.get_as(other, download).status_code, 404)
        for url in (listing, download):
            self.assertIn(APIClient().get(url, secure=True).status_code, (401, 403))

    def test_only_a_super_admin_opens_reports_in_the_admin(self):
        create_due_reports(at(2027, 1, 2))
        report = TutorMonthlyReport.objects.get()
        pages = [
            reverse("admin:content_tutormonthlyreport_changelist"),
            reverse("admin:content_tutormonthlyreport_change", args=[report.pk]),
            reverse("admin:content_tutormonthlyreport_pdf", args=[report.pk]),
        ]
        staff = get_user_model().objects.create_user("staff", is_staff=True)
        boss = get_user_model().objects.create_superuser("boss")
        for page in pages:
            self.client.force_login(staff)
            self.assertEqual(self.client.get(page, secure=True).status_code, 403)
            self.client.force_login(boss)
            self.assertEqual(self.client.get(page, secure=True).status_code, 200)


class StandardTutorShareTests(TutorFixture):
    """Bethuel's rule: every tutor gets 30% of every sale, unless their own agreement says otherwise."""

    def sell_class(self, tutor, paid, reference="LC-9"):
        booking = self.book(reference, paid + timedelta(days=1), LiveClassBooking.Status.CONFIRMED)
        TutorAvailabilitySlot.objects.filter(pk=booking.slot_id).update(tutor=tutor)
        booking.refresh_from_db()
        return record_live_class_sale(booking)

    def test_a_new_tutor_gets_thirty_percent_without_any_set_up(self):
        tutor = self.make_tutor("sipho")
        earning = self.sell_class(tutor, at(2026, 12, 5))
        self.assertEqual((earning.tutor_amount, earning.academy_amount), (Decimal("30.00"), Decimal("70.00")))
        self.sell_class(tutor, at(2026, 12, 6), "LC-10")
        self.assertEqual(TutorContract.objects.get(tutor=tutor).contract_reference, "STANDARD-SHARE")

    def test_a_tutors_own_agreement_wins_even_after_it_ended(self):
        self.assertEqual(self.sell_class(self.tutor, at(2026, 12, 5)).tutor_amount, Decimal("60.00"))
        TutorContract.objects.filter(pk=self.contract.pk).update(is_active=False)
        self.assertIsNone(self.sell_class(self.tutor, at(2026, 12, 6), "LC-10"))

    def test_no_standard_share_before_december_or_for_someone_who_is_not_a_tutor(self):
        tutor = self.make_tutor("sipho")
        self.assertIsNone(self.sell_class(tutor, at(2026, 11, 29)))
        tutor.groups.clear()
        self.assertIsNone(self.sell_class(tutor, at(2026, 12, 5), "LC-10"))
