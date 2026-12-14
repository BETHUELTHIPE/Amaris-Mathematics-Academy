from storages.backends.s3 import S3Storage


class PrivateSchoolUploads(S3Storage):
    def get_available_name(self, name, max_length=None):
        # UUID paths are allocated by UploadJob. Avoid a bucket listing or pre-upload HEAD.
        return name
