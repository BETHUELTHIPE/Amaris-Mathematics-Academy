"""A batch job does not need the site's long-lived signing key."""
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

os.environ.setdefault("DJANGO_SECRET_KEY", secrets.token_urlsafe(64))
db = os.environ.get("DATABASE_URL")
if db:
    parsed = urlsplit(db)
    options = dict(parse_qsl(parsed.query))
    cert = Path(__file__).resolve().parent / "certs" / "supabase-hosted-root-2021.crt"
    options.update(sslmode="verify-full", sslrootcert=str(cert.resolve(strict=True)))
    os.environ["DATABASE_URL"] = urlunsplit(parsed._replace(query=urlencode(options)))
    # Preserve the stronger SSL options instead of dj-database-url overriding sslmode.
    os.environ["DATABASE_SSL_REQUIRED"] = "false"
os.execv(sys.executable, [sys.executable, "/app/manage.py", *sys.argv[1:]])
