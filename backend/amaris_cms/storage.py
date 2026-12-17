"""Supabase S3 storage supporting existing bucket names with spaces."""

import boto3
from django.core.files.storage import Storage
from botocore.handlers import validate_bucket_name
from storages.backends.s3 import S3Storage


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


class UnconfiguredHomeworkStorage(Storage):
    """Allow Django startup but fail closed on any homework storage operation."""

    error_message = "Private homework storage is not configured."

    def _open(self, name, mode="rb"):
        raise OSError(self.error_message)

    def _save(self, name, content):
        raise OSError(self.error_message)

    def exists(self, name):
        raise OSError(self.error_message)

    def delete(self, name):
        raise OSError(self.error_message)


class UnconfiguredVideoRequestDocumentStorage(UnconfiguredHomeworkStorage):
    error_message = "Private video request document storage is not configured."


class HomeworkPrimaryS3Storage(S3Storage):
    """Use AWS credential discovery, not django-storages Supabase key settings."""

    def _create_session(self):
        # ECS uses its task-role credential endpoint; no explicit Supabase keys.
        return boto3.Session(region_name=self.region_name)
