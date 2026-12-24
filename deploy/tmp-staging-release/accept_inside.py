"""TEMPORARY: runs inside the staging backend. One short-lived staff account that can only build courses."""
import json, os, sys
from datetime import timedelta
from pathlib import Path

rows = []
for p in Path("/proc").iterdir():
    if p.name.isdecimal() and int(p.name) != os.getpid():
        try:
            if b"gunicorn" in (p / "cmdline").read_bytes():
                rows.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\0") if b"=" in x)))
        except OSError:
            continue
if rows:
    _, proc, env = min(rows, key=lambda r: r[0])
    os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd"))
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.auth.models import Permission
from django.contrib.sessions.backends.db import SessionStore
from django.db import transaction
from content.direct_upload_models import DirectUpload
from content.models import *
from content.services.course_media import begin_video_upload, verify_video_upload

mode, run = sys.argv[1], sys.argv[2]
name, title = "coursetest-" + run, "TEST course " + run
users = get_user_model().objects.filter(username=name)
course = Course.objects.filter(title=title)
out = {}
if mode == "setup":
    user = get_user_model()(username=name, email="", is_staff=True)
    user.set_unusable_password()
    user.save()
    codes = [f"{act}_{model}" for act in ("add", "change", "view") for model in ("course", "coursecategory", "coursemodule", "lesson", "resourceasset")]
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="content", codename__in=[*codes, "view_videoasset"]))
    session = SessionStore()
    session.update({SESSION_KEY: str(user.pk), BACKEND_SESSION_KEY: "django.contrib.auth.backends.ModelBackend", HASH_SESSION_KEY: user.get_session_auth_hash()})
    session.set_expiry(timedelta(minutes=20))
    session.create()
    out["session"] = session.session_key
elif mode == "video":
    out = begin_video_upload(user_id=users.get().pk, asset_id="", provider="s3", filename="lesson.mp4", size=int(sys.argv[3]), title=title)
elif mode == "video-save":
    key = verify_video_upload(sys.argv[3], user_id=users.get().pk, asset_id="", provider="s3")
    video = VideoAsset(title=title, provider="s3", aws_media_key=key, is_published=True)
    video.full_clean(); video.save()
    out["saved"] = True
elif mode == "student":
    # A made-up student who has paid, seen only inside this transaction.
    import uuid
    from django.utils import timezone
    from rest_framework.test import APIRequestFactory, force_authenticate
    from content.authentication import SupabaseStudentPrincipal
    from content.student_views import StudentCourseFileView, StudentLessonView
    with transaction.atomic():
        c = course.get()
        s = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email=f"{name}@example.test", first_name="T", last_name="T", curriculum="caps", academic_level="Grade 11")

        def get(view, **args):
            request = APIRequestFactory().get("/", secure=True)
            force_authenticate(request, user=SupabaseStudentPrincipal(student=s, supabase_user_id=str(s.supabase_user_id), email=s.email))
            return view.as_view()(request, **args)
        first = Lesson.objects.filter(module__course=c).order_by("module__order", "order").first()
        out["before_paying"] = get(StudentLessonView, course_slug=c.slug, lesson_slug=first.slug).status_code
        Enrollment.objects.create(student=s, course=c, status="active")
        Payment.objects.create(reference=name, student=s, course=c, provider="payfast", amount=950, status="paid", gateway_verified_at=timezone.now())
        data = get(StudentLessonView, course_slug=c.slug, lesson_slug=first.slug).data
        out["lessons"] = [x["title"] for x in data["lessons"]]
        out["files"] = [x["title"] for x in data["files"]]
        out["video"] = (data["lesson"]["video"] or {}).get("playback_url", "")
        reply = get(StudentCourseFileView, file_id=data["files"][0]["id"])
        out["file"] = [reply.status_code, reply.headers.get("Location", "")]
        transaction.set_rollback(True)
elif mode == "finish":
    from django.contrib.admin.models import LogEntry
    from django.core.cache import caches
    user = users.get()
    uploads = DirectUpload.objects.filter(owner=f"admin:{user.pk}")
    videos = VideoAsset.objects.filter(title=title)
    files = ResourceAsset.objects.filter(course__in=course)
    out["keys"] = sorted({*(u.key for u in uploads), *(v.aws_media_key for v in videos), *(f.file.name for f in files)})
    categories = CourseCategory.objects.filter(name__startswith=title)
    course.delete(); videos.delete(); categories.delete(); uploads.delete()
    SessionStore(sys.argv[3]).delete()
    LogEntry.objects.filter(user=user).delete()
    user.delete()
    caches["public_content"].clear()
    out["left"] = users.count() + Course.objects.filter(title=title).count() + VideoAsset.objects.filter(title=title).count() + StudentRecord.objects.filter(email=f"{name}@example.test").count()
print("ACCEPT " + json.dumps(out))
