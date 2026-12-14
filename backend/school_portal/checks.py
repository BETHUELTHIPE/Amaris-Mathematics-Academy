from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security)
def school_portal_release_checks(app_configs, **kwargs):
    if not settings.SCHOOLS_PORTAL_ENABLED:
        return []
    errors = []
    if settings.SCHOOLS_DEPLOYMENT_ENV != "staging":
        errors.append(Error("The school portal pilot can only run in staging.", id="school_portal.E001"))
    origin = urlsplit(settings.SCHOOLS_PORTAL_ORIGIN)
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.username
        or origin.password
        or origin.path not in ("", "/")
        or origin.query
        or origin.fragment
    ):
        errors.append(Error("Set a verified HTTPS school portal origin with no path.", id="school_portal.E002"))
    if settings.STORAGES.get("uploads", {}).get("BACKEND") != "school_portal.storage.PrivateSchoolUploads":
        errors.append(
            Error("Configure private school uploads with the staging bucket and KMS key.", id="school_portal.E003")
        )
    return errors
