"""Route Dashboard Library documents without changing existing CMS storage."""

from django.core.files.storage import Storage, default_storage, storages
from django.core.files.storage.handler import InvalidStorageError
from django.utils.deconstruct import deconstructible

from .services.direct_uploads import DirectUploadedFile, is_direct

AWS_LIBRARY_PREFIX = "tutor-library/v1/"


@deconstructible
class RoutedLibraryStorage(Storage):
    def backend_for(self, name):
        if is_direct(name):
            try:
                return storages["academy_media"]
            except InvalidStorageError as exc:
                raise OSError("Private AWS upload storage is not configured.") from exc
        if not name.startswith(AWS_LIBRARY_PREFIX):
            return default_storage
        try:
            return storages["tutor_library_aws"]
        except InvalidStorageError as exc:
            raise OSError("Private AWS Tutor Library storage is not configured.") from exc

    def _open(self, name, mode="rb"):
        return self.backend_for(name).open(name, mode)

    def save(self, name, content, max_length=None):
        if isinstance(content, DirectUploadedFile):
            return content.claim()
        # Delegate validation and uniqueness to the real storage. AWS keys are
        # randomized by upload_to and need no preflight HEAD/ListBucket check.
        return self.backend_for(name).save(name, content, max_length=max_length)

    def exists(self, name):
        return self.backend_for(name).exists(name)

    def size(self, name):
        return self.backend_for(name).size(name)

    def delete(self, name):
        return self.backend_for(name).delete(name)

    def url(self, name, **kwargs):
        storage = self.backend_for(name)
        if not getattr(storage, "querystring_auth", False):
            raise NotImplementedError("Use the authenticated Library download view.")
        return storage.url(name, **kwargs)
