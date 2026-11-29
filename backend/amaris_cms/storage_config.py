"""Keep Admin, tutor and student files in their designated private Supabase buckets."""

from pathlib import Path
from urllib.parse import urlsplit

ADMIN_BUCKET = "amaris-cms-files"
TUTOR_BUCKET = "amaris-tutor-files"
STUDENT_BUCKET = "Amaris Mathematics Academy"
STAGING_STORAGE_HOST = "atyhhjwwxgzeurnwayay.storage.supabase.co"
STAGING_ADMIN_BUCKET = "amaris-staging-admin"
STAGING_STUDENT_BUCKET = "amaris-staging-students"


def build_storage_config(
    *,
    debug: bool,
    required: bool,
    base_dir: Path,
    media_root: Path,
    endpoint: str,
    access_key: str,
    secret_key: str,
    admin_bucket: str,
    student_bucket: str,
    tutor_bucket: str,
    region: str,
    legacy_cms_prefix: bool,
) -> dict:
    values = (endpoint, access_key, secret_key, admin_bucket, student_bucket, tutor_bucket)
    if required or any(values):
        if not all(values) or not endpoint.startswith("https://"):
            raise RuntimeError(
                "Three private Supabase S3 buckets, HTTPS endpoint, and server-side S3 keys are required."
            )
        if urlsplit(endpoint).hostname == STAGING_STORAGE_HOST:
            expected_admin, expected_student = STAGING_ADMIN_BUCKET, STAGING_STUDENT_BUCKET
        else:
            expected_admin, expected_student = ADMIN_BUCKET, STUDENT_BUCKET
        if (admin_bucket, student_bucket, tutor_bucket) != (expected_admin, expected_student, TUTOR_BUCKET):
            raise RuntimeError(f"Admin: {expected_admin}; tutors: {TUTOR_BUCKET}; students: {expected_student}.")
        options = {
            "endpoint_url": endpoint,
            "region_name": region,
            "access_key": access_key,
            "secret_key": secret_key,
            "addressing_style": "path",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 300,
        }
        admin = {
            "BACKEND": "amaris_cms.storage.SupabaseS3Storage",
            "OPTIONS": {
                **options,
                "bucket_name": admin_bucket,
                "file_overwrite": False,
                # Preserve the existing key prefix for backwards-compatible reads.
                "location": "cms" if legacy_cms_prefix else "",
            },
        }
        student = {
            "BACKEND": "amaris_cms.storage.SupabaseS3Storage",
            "OPTIONS": {**options, "bucket_name": student_bucket, "file_overwrite": True},
        }
        tutor = qualifications = {
            "BACKEND": "amaris_cms.storage.SupabaseS3Storage",
            "OPTIONS": {**options, "bucket_name": tutor_bucket, "file_overwrite": False},
        }
        admin_private = admin
    elif debug:
        admin = {"BACKEND": "django.core.files.storage.FileSystemStorage"}
        student = {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": media_root / "student-private", "allow_overwrite": True},
        }
        tutor = {
            "BACKEND": "amaris_cms.storage.LocalPrivateStorage",
            "OPTIONS": {"location": base_dir / "private-tutor-files"},
        }
        admin_private = {
            "BACKEND": "amaris_cms.storage.LocalPrivateStorage",
            "OPTIONS": {"location": base_dir / "private-admin-files"},
        }
        qualifications = {
            "BACKEND": "amaris_cms.storage.LocalPrivateStorage",
            "OPTIONS": {"location": base_dir / "private-tutor-qualifications"},
        }
    else:
        # The rest of the site can start, but uploads cannot silently land on
        # ephemeral/public disk. REQUIRED=true also blocks startup above.
        admin = admin_private = student = tutor = qualifications = {
            "BACKEND": "amaris_cms.storage.UnconfiguredPrivateStorage"
        }
    return {
        "default": admin,
        "admin_private": admin_private,
        "role_media": {"BACKEND": "amaris_cms.storage.RoleMediaStorage"},
        "tutor_private": tutor,
        "tutor_qualifications": qualifications,
        "student_private": student,
        "student_data": student,
        "student_documents": student,
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
