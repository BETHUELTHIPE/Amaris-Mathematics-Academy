"""Clean up only a disposable, explicitly named staging StudentRecord."""
import re
from uuid import UUID
import django
inherit_staging_gunicorn()
django.setup()
from django.db import transaction
from content.models import StudentRecord
if str(UUID(USER_ID)) != USER_ID or not re.fullmatch(r"[0-9a-f]{20}", TAG) or ACTION != "cleanup":
    raise SystemExit("Unexpected synthetic fixture identity")
email=f"student-navigation-{TAG}@amaris-staging.invalid"
with transaction.atomic():
    student=StudentRecord.objects.select_for_update().filter(supabase_user_id=USER_ID).first()
    if student is not None:
        if student.email != email:
            raise SystemExit("Staging fixture cleanup refused the unexpected record")
        student.delete()
    if StudentRecord.objects.filter(supabase_user_id=USER_ID).exists():
        raise SystemExit("Synthetic staging record did not clear")
print("STUDENT_NAVIGATION_FIXTURE_CLEANUP_VERIFIED",flush=True)
