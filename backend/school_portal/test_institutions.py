import hashlib
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .directory import autocomplete
from .directory_import import DBE_URL, normalized_name, reconcile, tvet_codes
from .forms import SchoolRegistrationForm
from .institutions import grant_member_access, register_claim, verify_primary
from .models import DirectoryEntry, ExamBody, Institution, SchoolMember, Sector
from .test_https_client import SchoolHTTPSClient
from .uploads import require_access

SOURCE = {
    "source_period": "2025-Q3",
    "source_url": DBE_URL,
    "status": "OPEN",
}


def entry_record(**changes):
    data = {
        "source_key": "100200300",
        "official_identifier": "100200300",
        "name": "Polokwane Primary",
        "town": "Polokwane",
        "suburb": "Nirvana",
        "province": "LP",
        "sector": Sector.PUBLIC,
        "exam_body": ExamBody.CAPS,
        "exam_source": "DEFAULT",
        "kind": DirectoryEntry.Kind.SCHOOL,
        "claimable": True,
        **SOURCE,
    }
    data.update(changes)
    return data


def registration(entry=None, **changes):
    data = {
        "directory_entry": entry,
        "unlisted": not entry,
        "name": "A test institution",
        "town": "Test town",
        "province": "GP",
        "sector": Sector.CET,
        "exam_body": "",
        "address": "Test address",
        "admin_name": "Test contact",
        "admin_email": "school-office@example.test",
        "admin_cell": "+27712345678",
        "password": "test-fixture-not-a-real-password!",
    }
    data.update(changes)
    return data


@override_settings(
    SCHOOLS_PORTAL_ENABLED=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "school-dir-tests"}},
)
class InstitutionDirectoryTests(TestCase):
    def setUp(self):
        self.entry = DirectoryEntry.objects.create(source="DBE", **entry_record())

    def mark_verified(self, member):
        SchoolMember.objects.filter(pk=member.pk).update(verified_at=timezone.now())

    def test_directory_searches_and_ranks_official_identifiers(self):
        other = DirectoryEntry.objects.create(
            source="DBE", **entry_record(source_key="100200301", official_identifier="100200301", name="A School")
        )
        self.assertEqual({row["id"] for row in autocomplete("1002003")}, {str(self.entry.pk), str(other.pk)})
        self.assertEqual(autocomplete("100200300")[0]["id"], str(self.entry.pk))
        self.assertEqual(autocomplete("10"), [])

    def test_reported_emis_is_unverified_even_if_it_matches_a_directory_record(self):
        form = SchoolRegistrationForm(
            registration(
                sector=Sector.PUBLIC,
                exam_body=ExamBody.CAPS,
                reported_identifier="100200300",
            )
        )
        self.assertTrue(form.is_valid(), form.errors)
        member = register_claim(form.cleaned_data)
        self.mark_verified(member)
        self.assertEqual(member.school.reported_identifier, "100200300")
        self.assertTrue(member.school.identifier.startswith("PENDING-"))
        self.assertIsNone(member.school.directory_entry_id)
        with self.assertRaises(PermissionDenied):
            require_access(member.user, member.school)
        self.assertEqual([row["id"] for row in autocomplete("100200300")], [str(self.entry.pk)])

    def test_manual_emis_is_optional_and_rejects_invalid_input(self):
        data = registration(sector=Sector.PUBLIC, exam_body=ExamBody.CAPS)
        self.assertTrue(SchoolRegistrationForm(data).is_valid())
        form = SchoolRegistrationForm({**data, "reported_identifier": "123ABC"})
        self.assertFalse(form.is_valid())
        self.assertIn("reported_identifier", form.errors)

    def test_directory_controls_sector_and_public_ieb_is_flagged_not_rejected(self):
        member = register_claim(registration(self.entry, exam_body=ExamBody.IEB))
        self.assertEqual(member.school.sector, Sector.PUBLIC)
        self.assertEqual(member.requested_exam_body, ExamBody.IEB)
        self.assertTrue(member.school.needs_exam_review)
        self.assertFalse(member.active)
        with self.assertRaises(PermissionDenied):
            require_access(member.user, member.school)
        with self.assertRaises(ValidationError):
            verify_primary(member.school_id, member_id=member.pk, exam_body=ExamBody.IEB)
        self.mark_verified(member)
        school = verify_primary(member.school_id, member_id=member.pk, exam_body=ExamBody.IEB)
        self.assertEqual(school.primary_claimant_id, member.pk)
        self.assertFalse(require_access(member.user, school))
        self.assertIn("IEB", autocomplete("Polokwane")[0]["label"])

    def test_additional_verified_claim_needs_owner_approval(self):
        owner = register_claim(registration(self.entry))
        self.mark_verified(owner)
        school = verify_primary(owner.school_id, member_id=owner.pk, exam_body=ExamBody.CAPS)
        guest = register_claim(registration(self.entry, admin_email="second-contact@example.test"))
        self.assertEqual(guest.school_id, school.pk)
        self.assertEqual(Institution.objects.count(), 1)
        self.mark_verified(guest)
        with self.assertRaises(PermissionDenied):
            require_access(guest.user, school)
        with self.assertRaises(PermissionDenied):
            grant_member_access(school.pk, guest.user, guest.pk)
        with self.assertRaises(ValidationError):
            verify_primary(school.pk, member_id=guest.pk, exam_body=ExamBody.CAPS)
        grant_member_access(school.pk, owner.user, guest.pk)
        self.assertFalse(require_access(guest.user, school))

    def test_unlisted_registration_stays_private_and_cannot_upload(self):
        member = register_claim(registration(exam_body=ExamBody.CET))
        self.mark_verified(member)
        self.assertTrue(member.school.identifier.startswith("PENDING-"))
        self.assertIsNone(member.school.directory_entry_id)
        self.assertTrue(member.school.needs_exam_review)
        self.assertFalse(autocomplete("test town"))
        staff = get_user_model().objects.create_superuser(username="support", password="P-fixture!")
        with self.assertRaises(PermissionDenied):
            require_access(staff, member.school)
        with self.assertRaises(ValidationError):
            verify_primary(member.school_id, member_id=member.pk, exam_body=ExamBody.CET)

    def test_tvet_parent_is_searchable_but_claim_is_attached_to_campus(self):
        parent = DirectoryEntry.objects.create(
            source="DHET-TVET",
            **entry_record(
                source_key="c01",
                official_identifier="303",
                name="Example Technical College",
                sector=Sector.TVET,
                exam_body=ExamBody.NCV,
                kind=DirectoryEntry.Kind.COLLEGE,
                claimable=False,
            ),
        )
        campus = DirectoryEntry.objects.create(
            source="DHET-CAMPUS",
            parent=parent,
            **entry_record(
                source_key="10011",
                official_identifier="10011",
                name="Example Campus",
                sector=Sector.TVET,
                exam_body=ExamBody.NCV,
                kind=DirectoryEntry.Kind.CAMPUS,
            ),
        )
        with self.assertRaises(ValidationError):
            register_claim(registration(parent))
        claimant = register_claim(registration(campus))
        self.assertEqual(claimant.school.directory_entry_id, campus.pk)
        self.assertIn("TVET campus of Example Technical College", autocomplete("Example Campus")[0]["label"])

    def test_directory_rate_limit_projection_and_20_results(self):
        for index in range(23):
            DirectoryEntry.objects.create(
                source="DBE",
                **entry_record(
                    source_key=str(100200400 + index),
                    name=f"Searchable academy {index}",
                    town="Uniondale",
                ),
            )
        browser = SchoolHTTPSClient(REMOTE_ADDR="192.0.2.41")
        route = reverse("school_portal:directory-search")
        self.assertEqual(browser.get(route, {"q": "Un"}).json(), {"results": []})
        response = browser.get(route, {"q": "Uniondale"})
        self.assertEqual(response.status_code, 200)
        rows = response.json()["results"]
        self.assertEqual(len(rows), 20)
        self.assertNotIn("admin_email", rows[0])
        self.assertNotIn("source_url", rows[0])
        for _ in range(89):
            last = browser.get(route, {"q": "Uniondale"})
        self.assertEqual(last.status_code, 200)
        self.assertEqual(browser.get(route, {"q": "Uniondale"}).status_code, 429)

    def test_postgresql_trigram_is_typo_tolerant(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigram matching")
        self.assertFalse(DirectoryEntry.objects.filter(name__icontains="Polokwnae").exists())
        self.assertEqual(autocomplete("Polokwnae")[0]["id"], str(self.entry.pk))

    def test_import_reruns_preserve_identifier_and_flag_missing(self):
        other = entry_record(source_key="123456789", official_identifier="123456789", name="Sample", town="")
        first = entry_record()
        reconcile("DBE", [first, other], commit=True)
        expected = DirectoryEntry.objects.get(source="DBE", source_key=first["source_key"]).pk
        changed = {**first, "name": "Renamed Primary"}
        counts, missing = reconcile("DBE", [changed], commit=True)
        self.assertEqual(sum(counts.values()), 1)
        self.assertEqual(missing, ["123456789"])
        self.assertEqual(DirectoryEntry.objects.get(source_key=first["source_key"]).pk, expected)
        self.assertFalse(DirectoryEntry.objects.get(source_key=other["source_key"]).present)
        self.assertFalse(autocomplete("Sample"))

    def test_tvet_provider_codes_preserve_alphanumeric_campus_codes(self):
        register = (
            "PARENT_PROVIDER_CODE PARENT_ETQE_ID PROVIDER_CODE ETQE_ID PROVIDER_NAME\n"
            "106  541  106  541  False Bay TVET College - Central Office  postal data\n"
            "106  541  Nherr3LGRS14093093  541  False Bay TVET College - Campus  postal data\n"
            "801  541  801  541  Tshwane South TVET College - Central Office  postal data\n"
            "801  541  899990802  541  Tshwane South TVET College - Atteridgeville Campus  postal data\n"
        )
        with patch("school_portal.directory_import.pdf_text", return_value=register):
            parents, campuses = tvet_codes(Path("fixture.pdf"))
        self.assertEqual(parents, {"falsebay": "106", "tshwanesouth": "801"})
        self.assertEqual(
            [(parent, code) for parent, code, _ in campuses],
            [
                ("106", "Nherr3LGRS14093093"),
                ("801", "899990802"),
            ],
        )

    def test_tvet_refresh_preserves_campus_links_through_legacy_key_and_rename(self):
        name = "Tshwane South TVET College"
        legacy_key = hashlib.sha256(normalized_name(name).encode()).hexdigest()[:28]
        values = entry_record(
            source_key=legacy_key,
            official_identifier="801",
            name=name,
            kind=DirectoryEntry.Kind.COLLEGE,
            claimable=False,
            sector=Sector.TVET,
            exam_body=ExamBody.NCV,
            exam_source="DHET",
        )
        college = DirectoryEntry.objects.create(source="DHET-TVET", **values)
        campus = DirectoryEntry.objects.create(
            source="DHET-CAMPUS",
            **entry_record(
                source_key="899990802",
                official_identifier="899990802",
                name="Atteridgeville Campus",
                sector=Sector.TVET,
                exam_body=ExamBody.NCV,
                exam_source="DHET",
                kind=DirectoryEntry.Kind.CAMPUS,
                parent=college,
            ),
        )
        updated = {**values, "source_key": "801", "name": "Renamed TVET College"}
        self.assertEqual(reconcile("DHET-TVET", [updated], commit=False)[1], [])
        college.refresh_from_db()
        self.assertEqual(college.source_key, legacy_key)
        for _ in range(2):
            self.assertEqual(reconcile("DHET-TVET", [updated], commit=True)[1], [])
        self.assertEqual(DirectoryEntry.objects.filter(source="DHET-TVET").count(), 1)
        college.refresh_from_db()
        campus.refresh_from_db()
        self.assertEqual(campus.parent_id, college.pk)
        self.assertEqual(college.source_key, "801")
        self.assertEqual(college.name, "Renamed TVET College")

    def test_unlisted_explicit_official_evidence_unlocks_only_reviewed_claim(self):
        member = register_claim(registration(exam_body=ExamBody.CET))
        self.mark_verified(member)
        verified = verify_primary(
            member.school_id,
            member_id=member.pk,
            exam_body=ExamBody.CET,
            official_identifier="CET-FIXTURE",
            official_evidence="https://www.dhet.gov.za/verified-test-fixture",
        )
        self.assertEqual(verified.directory_entry.source, "MANUAL")
        self.assertEqual(verified.identifier, "CET-CET-FIXTURE")
        self.assertFalse(require_access(member.user, verified))
