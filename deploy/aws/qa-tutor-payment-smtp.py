"""Synthetic, isolated confirmation proof for the immutable Amaris backend."""
import json
import os
import sys
import time
from urllib.request import urlopen

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.test import Client
from django.urls import reverse

from amaris_cms.celery import app
from content.models import SiteSettings
from content.services.official_letterhead import ACADEMY_LOGO_URL
from content.test_tutor_finance import ProductionTutorFinanceTests
from content.tutor_finance_models import TutorPayout

BASE = "http://payout-letterhead-mail:8025/api/v1/"
SUBJECT = "Amaris tutor payment confirmation"
RECIPIENT = "finance.tutor@example.test"


def request(path):
    with urlopen(BASE + path, timeout=4) as response:
        return json.load(response)


def messages():
    return request("messages")["messages"] or []


def seed():
    assert not SiteSettings.objects.exists() and not TutorPayout.objects.exists()
    assert not messages()
    SiteSettings.objects.create(
        site_name="Amaris Mathematics Academy",
        managing_director="Amaris Test Director",
        phone="010 555 0100",
        address="Amaris QA address",
        email="admin@example.test",
    )
    sample = ProductionTutorFinanceTests()
    sample.setUp()
    payout, owner, form = sample.manual_eft_fixture()
    assert not payout.receipt_emailed_at and payout.state == TutorPayout.State.AWAITING_PROVIDER
    assert not messages()
    url = reverse("admin:content_tutorpayout_record_eft", args=(payout.pk,))
    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    client.force_login(owner)
    assert client.get(url, secure=True).status_code == 200
    form["csrfmiddlewaretoken"] = client.cookies[settings.CSRF_COOKIE_NAME].value
    assert client.post(url, form, secure=True, HTTP_REFERER="https://localhost" + url).status_code == 302
    payout.refresh_from_db()
    assert payout.recorded_by_id == owner.pk and payout.state == TutorPayout.State.PAID
    assert not messages() and not payout.receipt_emailed_at
    print("PASS: secure admin POST committed a synthetic settled EFT; no email before worker.")


def beat():
    task = settings.CELERY_BEAT_SCHEDULE["email-tutor-payout-receipts"]
    assert task["options"]["queue"] == "notifications" and task["schedule"] == 60.0
    app.Beat(schedule="/tmp/synthetic-payout-beat", loglevel="INFO").run()


def payout_messages():
    return [row for row in messages() if row.get('Subject') == SUBJECT]


def verify():
    for _ in range(40):
        rows = payout_messages()
        if rows:
            break
        time.sleep(3)
    assert len(rows) == 1, "Expected exactly one accepted SMTP email."
    msg = request("message/" + rows[0]["ID"])
    assert msg["Subject"] == SUBJECT
    assert [e["Address"] for e in msg["To"]] == [RECIPIENT]
    assert msg["From"]["Address"] == "admin@example.test"
    assert not msg.get("Cc") and not msg.get("Bcc")
    html, plain = msg["HTML"], msg["Text"]
    assert ACADEMY_LOGO_URL in html and "#ffcc66" in html and "<table" in html
    for expected in ("Amaris Mathematics Academy", "Managing Director", "Amaris QA address",
                     "Tutor payment confirmation", "Amount paid: R 150.00",
                     "BANK-EFT-12345", "Amaris recorded your EFT"):
        assert expected in html and expected in plain, expected
    for private in ("1000001234", "confidential.student@example.test"):
        assert private not in plain and private not in html
    payout = TutorPayout.objects.get(provider_reference="BANK-EFT-12345")
    for _ in range(10):
        if payout.receipt_emailed_at:
            break
        time.sleep(1)
        payout.refresh_from_db()
    assert payout.receipt_emailed_at, "Worker never marked receipt accepted."
    print("PASS: real SMTP inbox captured one tutor-only confirmation in branded HTML and plain text.")
    time.sleep(65)
    assert len(payout_messages()) == 1, "A subsequent Beat scan sent a duplicate receipt."
    print("PASS: a second scheduled run did not send another email.")


if __name__ == "__main__":
    {"seed": seed, "beat": beat, "verify": verify}[sys.argv[1]]()
