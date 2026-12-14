from datetime import datetime,date,timedelta,timezone as tz
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase,override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from .models import MarketingPermission,RegistrationReport
from .reports import create_report,workbook,digest_contact
from .tasks import deliver,run_registration_reports

@override_settings(AMARIS_REGISTRATION_REPORT_COVERAGE_VERIFIED=True,AMARIS_REGISTRATION_REPORTS_ENABLED=True,
    AMARIS_REGISTRATION_REPORT_ADMIN_EMAIL="admin@example.test",AMARIS_REGISTRATION_REPORT_ADMIN_URL="https://staging.example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationReportTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_superuser(username="admin",email="admin@example.test",password="fixture-password")
        self.start=date(2026,12,11); self.end=date(2026,12,18)
        self.rows=[]
        for i in range(4):
            self.rows.append({"id":str(uuid4()),"registered":datetime(2026,12,12,tzinfo=tz.utc),"verified":datetime(2026,12,12,tzinfo=tz.utc),
                "first":"=2+2" if i==0 else "Fixture","last":"Learner","email":f"lead{i}@example.test",
                "mobile":"0712345678","institution":"Fixture institution","level":"University","province":"GP"})
        self.grant(self.rows[0],"email")
        self.grant(self.rows[1],"phone")
        self.grant(self.rows[2],"email")
    def grant(self,row,ch,granted=True):
        return MarketingPermission.objects.create(account_id=row["id"],channel=ch,granted=granted,adult_verified=True,
            contact_digest=digest_contact(ch,row["email" if ch=="email" else "mobile"]),evidence_reference="Synthetic consent",recorded_by=self.admin)
    def exclusion(self,rows):
        return {self.rows[2]["id"]},set()
    @patch("registration_reports.reports.registration_source")
    @patch("registration_reports.reports.account_exclusions")
    def test_excel_and_revocation(self,excluded,source):
        source.return_value=self.rows;excluded.side_effect=self.exclusion
        report=create_report("weekly",self.start,self.end)
        self.assertEqual(report.summary["new_registrations"],4)
        self.assertEqual(report.summary["new_without_purchase_or_entitlement"],3)
        self.assertEqual(report.summary["contactable_at_capture"],2)
        wb=load_workbook(BytesIO(workbook(report)))
        sheet=wb["Approved follow-up"]
        self.assertEqual(sheet.max_row,3)
        data=list(sheet.values)
        self.assertTrue(any(row[2]=="lead0@example.test" and row[3] is None for row in data))
        self.assertTrue(any(row[2] is None and row[3]=="0712345678" for row in data))
        self.assertTrue(any(c.value=="=2+2" and c.data_type=="s" for row in sheet for c in row))
        self.grant(self.rows[0],"email",False)
        self.assertEqual(load_workbook(BytesIO(workbook(report)))["Approved follow-up"].max_row,2)
        self.assertEqual(create_report("weekly",self.start,self.end).pk,report.pk)
    @patch("registration_reports.reports.registration_source")
    @patch("registration_reports.reports.account_exclusions")
    def test_delivery_and_archive_admin(self,excluded,source):
        source.return_value=self.rows;excluded.side_effect=self.exclusion
        report=create_report("weekly",self.start,self.end)
        self.assertTrue(deliver(report))
        self.assertFalse(deliver(report))
        self.assertEqual(len(mail.outbox),1)
        self.assertEqual(mail.outbox[0].to,["admin@example.test"])
        self.assertTrue(mail.outbox[0].attachments[0][0].endswith(".xlsx"))
        report.refresh_from_db();self.assertEqual(report.delivery_status,"sent")
        url=reverse("admin:registration_report_excel",args=[report.pk])
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url,secure=True).status_code,200)
        staff=get_user_model().objects.create_user(username="ordinary",password="fixture",is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(url,secure=True).status_code,403)
    @patch("registration_reports.tasks.create_report")
    @patch("registration_reports.tasks.deliver")
    def test_schedule_friday_and_monthly(self,send,create):
        create.return_value.delivery_status="pending"
        with patch("registration_reports.tasks.timezone.now",return_value=datetime(2026,12,18,6,tzinfo=tz.utc)):
            run_registration_reports()
        create.assert_called_once_with("weekly",date(2026,12,11),date(2026,12,18))
        send.assert_called_once()
        create.reset_mock();send.reset_mock()
        with patch("registration_reports.tasks.timezone.now",return_value=datetime(2027,1,1,6,tzinfo=tz.utc)):
            run_registration_reports()
        create.assert_any_call("monthly",date(2026,12,1),date(2027,1,1))
    @override_settings(AMARIS_REGISTRATION_REPORT_COVERAGE_VERIFIED=False)
    def test_unverified_coverage_blocks_report(self):
        with self.assertRaises(RuntimeError): create_report("weekly",self.start,self.end)
