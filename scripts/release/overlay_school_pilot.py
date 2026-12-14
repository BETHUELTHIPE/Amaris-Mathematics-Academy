"""Patch only the school app into the exact active staging backend image."""
from pathlib import Path

SETTINGS = Path("/app/amaris_cms/settings.py")
URLS = Path("/app/amaris_cms/urls.py")
PILOT = Path("/tmp/pilot-settings.py")
MARKER = "# School onboarding is not exposed until private storage and the staging flow are verified."


def insert_once(text, anchor, body):
    if text.count(anchor) != 1:
        raise ValueError(f"Staging source does not match the audited integration point: {anchor!r}")
    return text.replace(anchor, anchor + body, 1)


old = SETTINGS.read_text()
routes = URLS.read_text()
rehearsed = MARKER in old
if rehearsed != ('include("school_portal.urls")' in routes):
    raise ValueError("School settings and URL wiring do not agree.")
if rehearsed:
    if old.count(MARKER) != 1:
        raise ValueError("Cannot refresh a duplicate pilot marker.")
    old = old.split(MARKER, 1)[0].rstrip() + "\n"
packages = (
    "django.contrib.postgres",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "school_portal.apps.SchoolPortalConfig",
    "school_backups.apps.SchoolBackupsConfig",
)
snippet = "".join(f'\n    "{package}",' for package in packages if ('"' + package + '"') not in old)
settings = insert_once(old, "INSTALLED_APPS = [", snippet)
if "django_otp.middleware.OTPMiddleware" not in settings:
    settings = insert_once(settings, '"django.contrib.auth.middleware.AuthenticationMiddleware",',
                           '\n    "django_otp.middleware.OTPMiddleware",')
extension = MARKER + PILOT.read_text().split(MARKER, 1)[1]
auth = """AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "school_portal.learner_auth.SchoolLearnerBackend",
]"""
if extension.count(auth) != 1:
    raise ValueError("Unexpected Django authentication change in the pilot settings.")
extension = extension.replace(auth, '''AUTHENTICATION_BACKENDS = [
    *globals().get("AUTHENTICATION_BACKENDS", ["django.contrib.auth.backends.ModelBackend"]),
    "school_portal.learner_auth.SchoolLearnerBackend",
]''')
if not rehearsed:
    routes = insert_once(routes, 'path("admin/", admin.site.urls),',
                         '\n    path("schools/", include("school_portal.urls")),')
SETTINGS.write_text(settings + "\n\n" + extension)
URLS.write_text(routes)
