"""Provision the missing staging CMS singleton without touching unrelated content."""

import json
import sys

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from amaris_cms.database_policy import assert_supabase_database
from content.models import SiteSettings

STAGING_SUPABASE_PROJECT = "atyhhjwwxgzeurnwayay"
STAGING_SITE_ORIGIN = "https://16.171.164.5"
PUBLIC_BRAND_FIELDS = frozenset({"managing_director", "phone", "email", "address", "business_hours"})


def require_staging_database():
    """Check the actual Django write alias against the known dedicated staging project."""
    database = connections["default"].settings_dict
    if settings.SUPABASE_PROJECT_REF != STAGING_SUPABASE_PROJECT or database["NAME"] != "postgres":
        raise CommandError("Refusing to seed site settings outside the dedicated AWS staging database.")
    try:
        assert_supabase_database(database, STAGING_SUPABASE_PROJECT)
    except RuntimeError:
        raise CommandError("Refusing to seed site settings outside the dedicated AWS staging database.") from None


def read_public_brand():
    """Only accept explicitly verified public values; never use the old model defaults."""
    try:
        raw = sys.stdin.read(8193)
        if len(raw) > 8192:
            raise ValueError
        values = json.loads(raw)
        if not isinstance(values, dict) or values.keys() != PUBLIC_BRAND_FIELDS:
            raise ValueError
        if not all(isinstance(value, str) and value.strip() for value in values.values()):
            raise ValueError
        return {field: value.strip() for field, value in values.items()}
    except (ValueError, OSError):
        raise CommandError("Supply the five verified public brand fields as a JSON object on stdin.") from None


class Command(BaseCommand):
    help = (
        "Create missing AWS staging SiteSettings. Pass --apply and supply the verified public "
        "managing_director, phone, email, address and business_hours as a JSON object on stdin."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Explicitly allow creating the missing staging row.")

    def handle(self, *args, **options):
        if not options["apply"]:
            raise CommandError("Nothing changed. Use --apply to provision the missing staging site settings.")
        require_staging_database()
        records = SiteSettings.objects.using("default")
        if records.exists():
            self.stdout.write("Existing AWS staging site settings were left unchanged.")
            return
        defaults = {
            **read_public_brand(),
            "site_name": "Amaris Mathematics Academy",
            "short_name": "Amaris",
            "website_url": STAGING_SITE_ORIGIN,
        }
        try:
            SiteSettings(**defaults).clean_fields()
        except ValidationError:
            raise CommandError("The verified public brand values did not pass the site settings model validation.") from None
        _, created = records.get_or_create(pk=1, defaults=defaults)
        if created:
            self.stdout.write(self.style.SUCCESS("Created the AWS staging site settings singleton."))
        else:
            self.stdout.write("Existing AWS staging site settings were left unchanged.")
