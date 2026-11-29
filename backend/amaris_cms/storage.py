"""Private application file storage on Supabase or Amazon S3."""

from botocore.handlers import validate_bucket_name
from django.core.files.storage import storages
from storages.backends.s3 import S3Storage

AWS_STORAGE_REGION = "eu-north-1"
AWS_STORAGE_BUCKETS = {
    "atyhhjwwxgzeurnwayay": "amaris-staging-storage-mirror-110156539003-eu-north-1",
    "epkcuseloinygkakxxdu": "amaris-production-storage-mirror-110156539003-eu-north-1",
}
AWS_BACKEND = "amaris_cms.storage.AwsPrimaryStorage"
SUPABASE_BACKEND = "amaris_cms.storage.SupabaseS3Storage"


def validate_supabase_bucket_name(params, **kwargs):
    # Supabase accepts spaces in bucket IDs. Validate a same-length surrogate
    # while keeping the original ID for the request path and signature.
    validation_params = dict(params)
    bucket = validation_params.get("Bucket")
    if isinstance(bucket, str):
        validation_params["Bucket"] = bucket.replace(" ", "-")
    validate_bucket_name(validation_params, **kwargs)


class SupabaseS3Storage(S3Storage):
    def _create_session(self):
        session = super()._create_session()
        session.events.unregister("before-parameter-build.s3", validate_bucket_name)
        session.events.register("before-parameter-build.s3", validate_supabase_bucket_name)
        return session


class AwsPrimaryStorage(S3Storage):
    """Keep physical AWS keys scoped to the application file prefixes."""

    def get_object_parameters(self, name):
        return {**super().get_object_parameters(name), "ExpectedBucketOwner": "110156539003"}


class AwsTutorStorage(AwsPrimaryStorage):
    """Keep legacy tutor applications readable at their original AWS admin keys."""

    def _open(self, name, mode="rb"):
        try:
            return super()._open(name, mode)
        except FileNotFoundError:
            if mode != "rb" or not name.startswith("tutor-applications/"):
                raise
            return storages["default"].open(name, mode)


def aws_file_storages(project_ref, admin_location, *, access_key, secret_key, security_token):
    bucket = AWS_STORAGE_BUCKETS.get(project_ref)
    if bucket is None:
        raise RuntimeError("AWS primary file storage requires the configured Amaris Supabase project.")
    if bool(access_key) != bool(secret_key) or (security_token and not access_key):
        raise RuntimeError("AWS primary file storage credentials are incomplete.")
    options = {
        "bucket_name": bucket,
        "region_name": AWS_STORAGE_REGION,
        "endpoint_url": f"https://s3.{AWS_STORAGE_REGION}.amazonaws.com",
        "addressing_style": "virtual",
        "signature_version": "s3v4",
        "default_acl": None,
        "custom_domain": None,
        "querystring_auth": True,
        "querystring_expire": 300,
    }
    if access_key:
        options.update(access_key=access_key, secret_key=secret_key, security_token=security_token or None)
    return {
        "default": {
            "BACKEND": AWS_BACKEND,
            "OPTIONS": {
                **options,
                "location": "django-admin/cms" if admin_location == "cms" else "django-admin",
                "file_overwrite": False,
            },
        },
        "student_private": {
            "BACKEND": AWS_BACKEND,
            "OPTIONS": {**options, "location": "students", "file_overwrite": True},
        },
        "tutor_qualifications": {
            "BACKEND": "amaris_cms.storage.AwsTutorStorage",
            "OPTIONS": {**options, "location": "tutors", "file_overwrite": False},
        },
    }
