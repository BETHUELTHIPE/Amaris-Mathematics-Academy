"""Shared access and idempotency controls for private tutor documents."""


class UploadConflict(Exception):
    pass


def approved_tutor(user):
    return user.is_active and user.groups.filter(name="Tutors").exists()
