"""Read/write only disposable Library acceptance records."""
import json
import os
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import Client
from content.library_models import LibraryResource
from content.models import StudentRecord

settings_dict = connection.settings_dict
assert settings_dict["HOST"] == "student-e2e-db"
assert settings_dict["NAME"] == "student_e2e"
assert settings_dict["USER"] == "qa"
assert settings.EMAIL_BACKEND == "django.core.mail.backends.locmem.EmailBackend"

mode = os.environ["QA_LIBRARY_MODE"]
if mode == "actors":
    assert not LibraryResource.objects.exists()
    tutor_email, owner_email = (os.environ[key] for key in ("TUTOR_QA_EMAIL", "OWNER_QA_EMAIL"))
    assert tutor_email.endswith("@example.test") and owner_email.endswith("@example.test")
    user = get_user_model()
    tutor = user.objects.create_user(username="qa-library-tutor", email=tutor_email)
    tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
    staff = user.objects.create_user(
        username="qa-library-editor", email="library-editor@example.test", is_staff=True,
        password=os.environ["QA_STAFF_PASSWORD"],
    )
    staff.user_permissions.add(*Permission.objects.filter(
        content_type__app_label="content", codename__in=("view_libraryresource","change_libraryresource"),
    ))
    client = Client()
    assert client.login(username=staff.username,password=os.environ["QA_STAFF_PASSWORD"])
    StudentRecord.objects.create(
        email=owner_email, supabase_user_id=uuid.UUID(os.environ["OWNER_QA_ID"]),
        first_name="QA", last_name="Student",
    )
    account = settings.SESSION_COOKIE_NAME
    print("QA_JSON "+json.dumps({"name":account,"session":client.cookies[account].value}))
else:
    assert mode in {"published","hidden"}
    assert LibraryResource.objects.count() == 1
    item = LibraryResource.objects.get(title="QA FULFILLED ALGEBRA WORKSHEET")
    expected = os.environ.get("QA_RESOURCE")
    assert not expected or str(item.id) == expected
    assert item.uploaded_by.email == os.environ["TUTOR_QA_EMAIL"]
    assert item.sharing_permitted and item.is_published == (mode=="published")
    assert item.original_name=="qa-library-calculus.txt" and item.resource_type=="worksheet"
    assert not getattr(item.file.storage,"querystring_auth",False), "storage must be isolated"
    assert item.file.read() == b"Amaris synthetic Library worksheet\nDifferentiate x^2.\n"
    print("QA_JSON "+json.dumps({"id":str(item.id)}))
