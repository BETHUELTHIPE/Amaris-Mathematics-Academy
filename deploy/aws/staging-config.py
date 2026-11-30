"""Write private runtime settings for the dedicated Amaris AWS staging project."""

import argparse
import hmac
import ipaddress
import json
import os
import re
import secrets
import subprocess
import urllib.parse
from pathlib import Path

PROJECT = "atyhhjwwxgzeurnwayay"
SUPABASE_URL = f"https://{PROJECT}.supabase.co"
# One encrypted SecureString parameter per setting: <prefix>/<SETTING_NAME>.
# Seed them with deploy/aws/put-staging-source.sh. Override only for tests/other accounts.
SOURCE_PREFIX = os.environ.get("STAGING_SOURCE_SSM_PREFIX", "/amaris/aws-staging/source").rstrip("/")
REQUIRED_SOURCE = (
    "SUPABASE_URL",
    "DATABASE_URL",
    "SUPABASE_S3_ACCESS_KEY_ID",
    "SUPABASE_S3_SECRET_ACCESS_KEY",
)
SETTING_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def _json_documents(text):
    """Yield every JSON document in text (the AWS CLI may print one per page)."""
    decoder = json.JSONDecoder()
    position = 0
    while position < len(text):
        while position < len(text) and text[position].isspace():
            position += 1
        if position >= len(text):
            return
        document, position = decoder.raw_decode(text, position)
        yield document


def read_staging_source(prefix=SOURCE_PREFIX, run=subprocess.run):
    """Read the staging source settings from AWS SSM Parameter Store (decrypted)."""
    result = run(
        ["aws", "ssm", "get-parameters-by-path", "--path", prefix, "--with-decryption", "--output", "json"],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if result.returncode != 0:
        raise OSError("AWS SSM read failed")
    values = {}
    for document in _json_documents(result.stdout):
        for parameter in document.get("Parameters", []):
            name = parameter["Name"].rsplit("/", 1)[-1]
            if SETTING_NAME.fullmatch(name) and isinstance(parameter.get("Value"), str):
                values[name] = parameter["Value"]
    return values


def validate_database(source):
    if source["SUPABASE_URL"].rstrip("/") != SUPABASE_URL:
        raise ValueError("Unexpected staging Auth project.")
    dsn = urllib.parse.urlsplit(source["DATABASE_URL"])
    host = dsn.hostname or ""
    user = urllib.parse.unquote(dsn.username or "")
    direct = host == f"db.{PROJECT}.supabase.co" and user == "postgres"
    pooled = host.endswith(".pooler.supabase.com") and user == f"postgres.{PROJECT}"
    if dsn.scheme not in {"postgres", "postgresql"} or not (direct or pooled):
        raise ValueError("Unexpected staging database project.")
    if source.get("DATABASE_SCHEMA", "public") != "public":
        raise ValueError("Unexpected staging database schema.")


def store_settings(path, values):
    lines = []
    for key, value in values.items():
        if not isinstance(value, str) or any(character in value for character in ('\n', '\r', '\x00')):
            raise ValueError(f"Invalid value for {key}.")
        lines.append(f"{key}={value}\n")
    payload = "".join(lines).encode()
    if len(payload) > 4096:
        raise ValueError("Staging configuration exceeds the standard SecureString parameter size.")
    with path.open("xb") as stream:
        stream.write(payload)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("address", type=ipaddress.IPv4Address)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not args.address.is_global:
        parser.error("An AWS public IPv4 address is required.")
    os.umask(0o077)
    try:
        source = read_staging_source()
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Unable to read the staging source configuration from AWS SSM.") from None
    missing = [name for name in REQUIRED_SOURCE if not source.get(name)]
    if not (os.environ.get("STAGING_SUPABASE_PUBLISHABLE_KEY") or source.get("SUPABASE_PUBLISHABLE_KEY")):
        missing.append("SUPABASE_PUBLISHABLE_KEY")
    if missing:
        raise SystemExit(f"Missing staging source parameters under {SOURCE_PREFIX}: {', '.join(missing)}.")
    try:
        validate_database(source)
    except (KeyError, ValueError):
        raise SystemExit("The staging database isolation check failed.") from None

    address = str(args.address)
    site = f"https://{address}"
    key_file = args.directory / "django-key"
    django_secret = key_file.read_text().strip() if key_file.is_file() else secrets.token_urlsafe(64)
    publishable_key = os.environ.get("STAGING_SUPABASE_PUBLISHABLE_KEY") or source["SUPABASE_PUBLISHABLE_KEY"]
    frontend = {
        "SITE_URL": site,
        "SUPABASE_URL": SUPABASE_URL,
        "SUPABASE_PUBLISHABLE_KEY": publishable_key,
        "CMS_API_URL": "http://amaris-gateway:8080/api/v1",
        "PASSWORD_RECOVERY_SIGNING_SECRET": hmac.digest(
            django_secret.encode(), b"amaris/aws-staging/password-recovery", "sha256"
        ).hex(),
    }
    # The web-vitals routes report the deployed commit; the release workflow pins it as FRONTEND_SHA.
    if os.environ.get("FRONTEND_SHA"):
        frontend["RELEASE_GIT_SHA"] = os.environ["FRONTEND_SHA"]
    backend = {
        "DJANGO_DEBUG": "false",
        "DJANGO_SECRET_KEY": django_secret,
        "DJANGO_ALLOWED_HOSTS": address,
        "DJANGO_CSRF_TRUSTED_ORIGINS": site,
        "CORS_ALLOWED_ORIGINS": site,
        "SERVICE_ROLE": "web",
        "PUBLIC_SITE_URL": site,
        "PUBLIC_API_URL": site,
        "DATABASE_URL": source["DATABASE_URL"],
        "DATABASE_SCHEMA": "public",
        "DATABASE_SSL_REQUIRED": "true",
        "DATABASE_CONN_MAX_AGE": "60",
        "SUPABASE_DATABASE_REQUIRED": "true",
        "SUPABASE_PROJECT_REF": PROJECT,
        "SUPABASE_URL": SUPABASE_URL,
        "SUPABASE_PUBLISHABLE_KEY": publishable_key,
        "DJANGO_CACHE_URL": "redis://amaris-redis:6379/0",
        "DJANGO_PUBLIC_CACHE_URL": "redis://amaris-redis:6379/1",
        "CELERY_BROKER_URL": "redis://amaris-redis:6379/2",
        "CELERY_RESULT_BACKEND": "redis://amaris-redis:6379/3",
        "WEB_CONCURRENCY": "2",
        "PAYFAST_MODE": "sandbox",
        "PAYFAST_NOTIFY_URL": f"{site}/api/v1/payfast/itn/",
        "PAYSTACK_ENABLED": "false",
        "AI_ENQUIRY_AUTOREPLY_ENABLED": "false",
        "RELEASE_GIT_SHA": os.environ["BACKEND_SHA"],
        "EMAIL_BACKEND": "django.core.mail.backends.dummy.EmailBackend",
    }
    for suffix in ("MERCHANT_ID", "MERCHANT_KEY", "PASSPHRASE"):
        backend[f"PAYFAST_{suffix}"] = os.environ[f"PAYFAST_SANDBOX_{suffix}"]
    storage = {
        "SUPABASE_S3_ENDPOINT_URL": f"https://{PROJECT}.storage.supabase.co/storage/v1/s3",
        "SUPABASE_S3_ACCESS_KEY_ID": source.get("SUPABASE_S3_ACCESS_KEY_ID", ""),
        "SUPABASE_S3_SECRET_ACCESS_KEY": source.get("SUPABASE_S3_SECRET_ACCESS_KEY", ""),
        "SUPABASE_S3_ADMIN_BUCKET": "amaris-staging-admin",
        "SUPABASE_S3_STUDENT_BUCKET": "amaris-staging-students",
        "SUPABASE_S3_REGION": "eu-west-1",
    }
    if not all(storage.values()):
        raise SystemExit("The staging Supabase S3 credentials are missing.")
    backend.update(storage, SUPABASE_S3_REQUIRED="true")
    for key in ("SUPABASE_STORAGE_ENABLED", "TUTOR_BANK_FERNET_KEY"):
        if source.get(key):
            backend[key] = source[key]
    mail_fields = ("EMAIL_HOST", "EMAIL_PORT", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD",
                   "EMAIL_USE_TLS", "EMAIL_USE_SSL", "DEFAULT_FROM_EMAIL")
    mail = {key: source[key] for key in mail_fields if source.get(key)}
    if {"EMAIL_HOST", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD"} <= mail.keys():
        backend.update(mail, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend")
    store_settings(args.directory / "backend.env", backend)
    store_settings(args.directory / "frontend.env", frontend)
    print("Isolated staging runtime settings generated.")
    print(f"Staging SMTP {'configured' if '.smtp.' in backend['EMAIL_BACKEND'] else 'needs verification'}.")
    print("The runtime targets the private staging Supabase buckets.")


if __name__ == "__main__":
    main()
