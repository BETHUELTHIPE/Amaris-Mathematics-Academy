import json
from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from content.models import SiteSettings

COMMAND = "seed_aws_staging_site_settings"
SEED = "content.management.commands.seed_aws_staging_site_settings"

BRAND = {
    "managing_director": "Test Director",
    "phone": "+27 00 000 0000",
    "email": "office@example.test",
    "address": "1 Example Road",
    "business_hours": "Monday to Friday",
}


class AWSStagingSiteSettingsSeedTests(TestCase):
    def run_seed(self, brand=None):
        if brand is None:
            brand = BRAND
        with (
            patch(f"{SEED}.require_staging_database") as isolation_gate,
            patch(f"{SEED}.sys.stdin", StringIO(json.dumps(brand))),
        ):
            call_command(COMMAND, apply=True, stdout=StringIO())
        isolation_gate.assert_called_once_with()

    def test_seed_fixes_public_settings_and_bootstrap_on_the_staging_origin(self):
        url = reverse("site-settings")
        bootstrap_url = reverse("site-bootstrap")
        self.assertEqual(self.client.get(url, secure=True).status_code, 404)
        self.assertIsNone(self.client.get(bootstrap_url, secure=True).json()["settings"])

        self.run_seed()

        response = self.client.get(url, secure=True)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["site_name"], "Amaris Mathematics Academy")
        self.assertEqual(body["short_name"], "Amaris")
        self.assertEqual(body["website_url"], "https://16.171.164.5")
        self.assertEqual({field: body[field] for field in BRAND}, BRAND)
        self.assertEqual(self.client.get(bootstrap_url, secure=True).json()["settings"], body)

    def test_seed_cannot_overwrite_an_existing_row_or_read_brand_input(self):
        self.run_seed()
        with (
            patch(f"{SEED}.require_staging_database"),
            patch(f"{SEED}.read_public_brand") as brand_reader,
        ):
            call_command(COMMAND, apply=True, stdout=StringIO())
        brand_reader.assert_not_called()
        self.assertEqual(SiteSettings.objects.count(), 1)
        self.assertEqual(SiteSettings.objects.get().email, BRAND["email"])

    def test_refuses_to_apply_without_explicit_flag(self):
        with self.assertRaisesMessage(CommandError, "Use --apply"):
            call_command(COMMAND, stdout=StringIO())
        self.assertFalse(SiteSettings.objects.exists())

    @override_settings(SUPABASE_PROJECT_REF="unrelated")
    def test_refuses_unrelated_database_project_before_writing(self):
        with self.assertRaisesMessage(CommandError, "outside the dedicated AWS staging database"):
            call_command(COMMAND, apply=True, stdout=StringIO())
        self.assertFalse(SiteSettings.objects.exists())

    @override_settings(SUPABASE_PROJECT_REF="atyhhjwwxgzeurnwayay")
    def test_staging_project_label_alone_cannot_authorize_unrelated_connection(self):
        with self.assertRaisesMessage(CommandError, "outside the dedicated AWS staging database"):
            call_command(COMMAND, apply=True, stdout=StringIO())
        self.assertFalse(SiteSettings.objects.exists())

    def test_refuses_unverified_fields_and_does_not_store_model_defaults(self):
        with self.assertRaisesMessage(CommandError, "Supply the five verified public brand fields"):
            self.run_seed({**BRAND, "website_url": "https://unexpected.example.test"})
        self.assertFalse(SiteSettings.objects.exists())
