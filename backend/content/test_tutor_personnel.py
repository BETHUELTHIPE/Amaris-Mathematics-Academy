import tempfile
import uuid
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader
from rest_framework.test import APIClient
from content.authentication import SupabaseStudentAuthentication
from content.tutor_personnel_models import TutorPersonnelRecord as Record
from content.services.tutor_personnel import agreement_version, deliver_one


class PersonnelTests(TestCase):
    def setUp(self):
        group=Group.objects.create(name="Tutors")
        self.tutor=get_user_model().objects.create_user(username="hr-tutor",email="hr-tutor@example.test")
        self.other=get_user_model().objects.create_user(username="other-hr-tutor",email="other-hr-tutor@example.test")
        self.tutor.groups.add(group)
        self.other.groups.add(group)
        self.admin=get_user_model().objects.create_superuser(username="hr-admin",email="hr-admin@example.test",password="unit-test-only")
        self.client=APIClient()

    def req(self, method, name, args=(), data=None, user=None, verified=True):
        user=user or self.tutor
        payload={"id":str(uuid.uuid4()),"email":user.email,"email_confirmed_at":"2026-01-01T00:00:00Z" if verified else None}
        with patch.object(SupabaseStudentAuthentication,"_validate_token",return_value=payload):
            return getattr(self.client,method)(reverse(name,args=args), data=data, format="json", HTTP_AUTHORIZATION="Bearer test", secure=True)

    def test_private_contract_version_and_immutable_pdf(self):
        row=Record.objects.create(tutor=self.tutor,kind="contract",body="Administrator-reviewed test agreement, no real employment terms.",issued_by=self.admin)
        self.assertEqual(self.client.get(reverse("tutor-personnel"),secure=True).status_code,401)
        self.assertEqual(self.req("get","tutor-personnel",verified=False).status_code,401)
        self.assertEqual(self.req("get","tutor-personnel",user=self.other).data,[])
        data={"signed_name":"QA Tutor","consent":True,"version":agreement_version(row)}
        self.assertEqual(self.req("post","tutor-personnel-accept",[row.id],data,user=self.other).status_code,404)
        self.assertEqual(self.req("post","tutor-personnel-accept",[row.id],{**data,"version":"0"*64}).status_code,409)
        self.assertEqual(self.req("post","tutor-personnel-accept",[row.id],data).status_code,200)
        row.refresh_from_db()
        self.assertEqual(row.status,"accepted")
        self.assertTrue(bytes(row.pdf).startswith(b"%PDF"))
        original=bytes(row.pdf)
        for page in PdfReader(BytesIO(original)).pages:
            self.assertIn("Managing Director: Bethuel Moukangwe", page.extract_text())
            self.assertIn("27 Tshivhase Street", page.extract_text())
            self.assertTrue(page.images)
        self.assertEqual(self.req("post","tutor-personnel-accept",[row.id],data).status_code,200)
        row.refresh_from_db()
        self.assertEqual(bytes(row.pdf),original)
        self.assertEqual(self.req("get","tutor-personnel-download",[row.id],user=self.other).status_code,404)
        self.assertEqual(self.req("get","tutor-personnel-download",[row.id]).status_code,200)

    def test_contract_requires_written_signature_and_consent_before_any_acceptance(self):
        record = Record.objects.create(tutor=self.tutor, kind="contract", body="QA only test contract text.", issued_by=self.admin)
        valid = {"signed_name": "QA Tutor", "consent": True, "version": agreement_version(record)}
        for value in (None, "", "     ", "..", "1234"):
            with self.subTest(signature=value):
                details = {**valid, "signed_name": value}
                if value is None:
                    details.pop("signed_name")
                response = self.req("post", "tutor-personnel-accept", [record.id], details)
                self.assertEqual(response.status_code, 400)
                self.assertIn("signed_name", response.data)
        for consent in (False, None):
            details = {**valid, "consent": consent}
            if consent is None:
                details.pop("consent")
            response = self.req("post", "tutor-personnel-accept", [record.id], details)
            self.assertEqual(response.status_code, 400)
            self.assertIn("consent", response.data)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.Status.OFFERED)
        self.assertIsNone(record.submitted_at)
        self.assertIsNone(record.pdf)
        self.assertIsNone(record.emailed_at)
        response = self.req("post", "tutor-personnel-accept", [record.id], {**valid, "signed_name": "  Zoë   Ndlovu  "})
        self.assertEqual(response.status_code, 200)
        record.refresh_from_db()
        self.assertEqual(record.signed_name, "Zoë Ndlovu")

    def test_incomplete_leave_or_resignation_creates_no_record(self):
        tomorrow = str(timezone.localdate() + timedelta(days=1))
        base = {"id": str(uuid.uuid4()), "kind": "leave", "body": "Synthetic personnel request",
                "start_date": tomorrow, "end_date": tomorrow, "signed_name": "QA Tutor", "consent": True}
        for kind in ("leave", "resignation"):
            values = {**base, "kind": kind}
            if kind == "resignation":
                values.pop("end_date")
            for field in ("body", "start_date", "consent", "signed_name") + (("end_date",) if kind == "leave" else ()):
                with self.subTest(kind=kind, field=field):
                    data = {key: value for key, value in values.items() if key != field}
                    response = self.req("post", "tutor-personnel", data=data)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.data)
        self.assertFalse(Record.objects.exists())

    def test_leave_retry_and_dual_archive(self):
        today=timezone.localdate()+timedelta(days=1)
        data={"id":str(uuid.uuid4()),"kind":"leave","body":"Synthetic leave request","start_date":str(today),"end_date":str(today),"signed_name":"QA Tutor","consent":True}
        self.assertEqual(self.req("post","tutor-personnel",data={**data,"consent":False}).status_code,400)
        self.assertEqual(self.req("post","tutor-personnel",data=data).status_code,201)
        self.assertEqual(self.req("post","tutor-personnel",data=data).status_code,200)
        self.assertEqual(Record.objects.count(),1)
        row=Record.objects.get()
        with tempfile.TemporaryDirectory() as primary, tempfile.TemporaryDirectory() as backup:
            from django.conf import settings
            stores={**settings.STORAGES}
            for alias,location in (("tutor_personnel_primary",primary),("tutor_personnel_secondary",backup)):
                stores[alias]={"BACKEND":"django.core.files.storage.FileSystemStorage","OPTIONS":{"location":location}}
            with override_settings(STORAGES=stores,TUTOR_PERSONNEL_ADMIN_EMAIL=self.admin.email,EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
                self.assertTrue(deliver_one(row.pk))
                self.assertFalse(deliver_one(row.pk))
                self.assertEqual(len(mail.outbox),1)
                row.refresh_from_db()
                self.assertTrue(row.primary_at and row.backup_at and row.emailed_at)
