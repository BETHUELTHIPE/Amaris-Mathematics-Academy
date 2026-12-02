"""Verify the deployed recruitment journey using an authorised staging test identity."""

import os
from pathlib import Path
import re
import runpy
import secrets
import sys
import time

import boto3
import psycopg
import requests

ORIGIN = "https://16.171.164.5"
PROJECT = "atyhhjwwxgzeurnwayay"
RELEASE = "d1bbd2663780791be45c654eb0ec359ddd753a95"
APPLICATION = ORIGIN + "/api/v1/tutor-applications/"
MARKER = "STAGING QA ONLY — NOT AN EMPLOYMENT APPLICATION"
DOCUMENT = b"%PDF-1.7\nAmaris staging QA only; no personal or qualification data.\n%%EOF\n"
CATEGORIES = ("id", "cv", "matric", "academic", "tertiary", "other")


def get_session():
    email = os.environ["QA_EMAIL"].strip().lower()
    password = os.environ["QA_PASSWORD"]
    if not email or not password or email.endswith((".test", ".invalid", ".example", ".localhost")):
        raise SystemExit("BLOCK: no routable, protected staging applicant test credentials are configured.")
    tools = runpy.run_path(str(Path(__file__).with_name("tutor-dashboard-readiness.py")))
    config = tools["runtime"]()
    key = config.get("SUPABASE_PUBLISHABLE_KEY") or config.get("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY")
    key = key or config.get("SUPABASE_ANON_KEY")
    assert key
    ecs = boto3.Session(region_name="eu-north-1").client("ecs")
    service, = ecs.describe_services(
        cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"],
    )["services"]
    task = ecs.describe_task_definition(taskDefinition=service["taskDefinition"])["taskDefinition"]
    backend, = (row for row in task["containerDefinitions"] if row["name"] == "backend")
    recipients, = (row["value"] for row in backend["environment"] if row["name"] == "TUTOR_APPLICATION_ADMIN_EMAILS")
    assert recipients and inbox(email) not in {inbox(address) for address in recipients.split(",")}
    session, applicant = authenticate(email, password, key)
    return session, applicant, email, key, config


def inbox(address):
    address = address.strip().lower()
    local, _, domain = address.partition("@")
    if domain in {"gmail.com", "googlemail.com"}:
        return local.partition("+")[0].replace(".", "") + "@gmail.com"
    return address


def authenticate(email, password, key):
    auth = requests.post(
        f"https://{PROJECT}.supabase.co/auth/v1/token?grant_type=password",
        headers={"apikey": key}, json={"email": email, "password": password}, timeout=25,
    )
    auth.raise_for_status()
    payload = auth.json()
    user = payload["user"]
    assert user["email"].lower() == email and user["email_confirmed_at"]
    session = requests.Session()
    session.headers.update({"Authorization": "Bearer " + payload["access_token"]})
    return session, user["id"]


def create_test_alias(email, key, config):
    local, _, domain = email.partition("@")
    if domain not in {"gmail.com", "googlemail.com"}:
        raise SystemExit("BLOCK: a separate staging applicant account is required for this mailbox provider.")
    alias = f"{local.partition('+')[0]}+amaris-qa-{os.environ['GITHUB_RUN_ID']}@{domain}"
    password = secrets.token_urlsafe(36)
    admin_key = config.get("SUPABASE_SERVICE_ROLE_KEY") or config.get("SUPABASE_SECRET_KEY")
    management = os.getenv("SUPABASE_AUTH_MANAGEMENT_TOKEN")
    if not admin_key and management:
        response = requests.get(
            f"https://api.supabase.com/v1/projects/{PROJECT}/api-keys",
            headers={"Authorization": "Bearer " + management}, timeout=25,
        )
        response.raise_for_status()
        admin_key = next((item["api_key"] for item in response.json() if item["name"] == "service_role"), None)
    if not admin_key:
        raise SystemExit("BLOCK: staging authorisation to create a disposable applicant identity is unavailable.")
    created = requests.post(
        f"https://{PROJECT}.supabase.co/auth/v1/admin/users",
        headers={"apikey": admin_key, "Authorization": "Bearer " + admin_key},
        json={"email": alias, "password": password, "email_confirm": True}, timeout=25,
    )
    if created.status_code not in {200, 201}:
        raise SystemExit(f"BLOCK: creating a distinct staging QA identity returned HTTP {created.status_code}.")
    return authenticate(alias, password, key)

def get_application(session):
    response = session.get(APPLICATION, timeout=25)
    response.raise_for_status()
    return response.json()["application"]


def read_application(connection, applicant):
    with connection.transaction():
        connection.execute("SET TRANSACTION READ ONLY")
        return connection.execute(
            "SELECT full_name, acknowledgement_sent_at, admin_notice_sent_at "
            "FROM content_tutorapplication WHERE supabase_user_id = %s",
            [applicant],
        ).fetchone()


def run():
    version = requests.get(ORIGIN + "/health/version/", timeout=15)
    assert version.status_code == 200 and version.json()["git_sha"] == RELEASE
    session, applicant, email, key, config = get_session()
    with psycopg.connect(config["DATABASE_URL"], sslmode="require", connect_timeout=12, autocommit=True) as connection:
        existing = get_application(session)
        if existing:
            row = read_application(connection, applicant)
            if not row or row[0] != MARKER:
                session, applicant = create_test_alias(email, key, config)
                existing = get_application(session)
                assert existing is None
        if existing:
            application = existing
        else:
            form = {
                "full_name": MARKER, "phone": "0710000000", "country": "ZA", "province": "Gauteng",
                "city": "Pretoria", "qualification": "Synthetic QA document", "institution": "Synthetic QA institution",
                "subjects": "Mathematics", "programmes": "caps", "levels": "Grade 12", "experience_years": "0",
                "teaching_experience": "Synthetic staging test submission.",
                "availability": "Synthetic staging test submission.",
                "motivation": MARKER, "consent": "true",
            }
            documents = {
                f"document_{category}": (f"staging-qa-{category}.pdf", DOCUMENT, "application/pdf")
                for category in CATEGORIES
            }
            result = session.post(APPLICATION, data=form, files=documents, timeout=60)
            if result.status_code != 201:
                raise SystemExit(f"BLOCK: stage application submit returned HTTP {result.status_code}.")
            application = result.json()["application"]
        reference = application["reference"]
        assert re.fullmatch(r"AMARIS-TUTOR-[0-9A-F]{12}", reference)
        assert len(application["documents"]) == 6
        for document in application["documents"]:
            url = APPLICATION + "documents/" + document["id"] + "/"
            owned = session.get(url, timeout=25)
            assert owned.status_code == 200 and owned.content == DOCUMENT
            assert "no-store" in owned.headers.get("Cache-Control", "")
            anonymous = requests.get(url, timeout=25)
            assert anonymous.status_code in {401, 403}
        print(f"PASS: one marked staging application {reference} and six private documents verified.", flush=True)
        for _ in range(30):
            row = read_application(connection, applicant)
            if row and row[0] == MARKER and all(row[1:]):
                print(f"PASS: application {reference} has separate applicant and administrator SMTP acceptance timestamps.",
                      flush=True)
                return
            time.sleep(6)
        raise SystemExit(f"BLOCK: missing one or both SMTP acceptance markers for {reference}.")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"BLOCK: staging recruitment verification raised {type(exc).__name__}.", file=sys.stderr)
        raise SystemExit(1) from None
