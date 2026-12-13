"""A batch job does not need the site's long-lived signing key."""
import os
import secrets
import sys

os.environ.setdefault("DJANGO_SECRET_KEY", secrets.token_urlsafe(64))
os.execv(sys.executable, [sys.executable, "/app/manage.py", *sys.argv[1:]])
