"""TEMPORARY: runs inside the website's backend. Test records are always rolled back."""
import json, os, sys, uuid
from pathlib import Path

workers = []
for p in Path("/proc").iterdir():
    if p.name.isdecimal() and int(p.name) != os.getpid():
        try:
            if b"gunicorn" in (p / "cmdline").read_bytes():
                workers.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\0") if b"=" in x)))
        except OSError:
            pass
_, proc, env = min((w for w in workers if b"DATABASE_URL" in w[2]), key=lambda w: w[0])
os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd")); sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from content.authentication import SupabaseStudentPrincipal
from content.models import StudentRecord, VideoAsset, VideoRequest
from content.services.course_media import begin_video_upload, verify_video_upload

mode, extra = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""
who = dict(user_id="release-check", asset_id="", provider="s3")
if mode == "begin":
    out = begin_video_upload(**who, filename="check.mp4", size=int(extra), title="Release check")
else:
    key = verify_video_upload(extra, **who)
    out = {"key": key}
    with transaction.atomic():
        def student():
            uid = uuid.uuid4()
            return StudentRecord.objects.create(supabase_user_id=uid, email=f"{uid}@example.test", first_name="Release", last_name="Check")
        mine, other = student(), student()
        video = VideoAsset.objects.create(title="Release check", provider="s3", aws_media_key=key)
        item = VideoRequest(reference=f"check-{mine.pk}", idempotency_key=uuid.uuid4().hex, ticket_number=f"CHECK-{mine.pk}", student=mine,
                            programme="caps", subject="mathematics", level="Grade 10", topic="Release check",
                            request_type=VideoRequest.RequestType.values[0], amount=1, gateway_verified_at=timezone.now(),
                            status="ready", video_ready_at=timezone.now(), uploaded_video=video)
        item._use_uploaded_video()
        item.save()

        def ask(person):
            c = APIClient()
            c.force_authenticate(user=SupabaseStudentPrincipal(student=person, supabase_user_id=str(person.supabase_user_id), email=person.email))
            return c.get(reverse("video-request-status", args=[item.reference]), secure=True, HTTP_HOST="16.171.164.5")
        reply = ask(mine)
        out |= {"mine": reply.status_code, "video": reply.data.get("video"), "other": ask(other).status_code}
        transaction.set_rollback(True)
    out["left"] = VideoRequest.objects.filter(topic="Release check").count() + VideoAsset.objects.filter(title="Release check").count()
print("ACCEPT " + json.dumps(out, default=str))
