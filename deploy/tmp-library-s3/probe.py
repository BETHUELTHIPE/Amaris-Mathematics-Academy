import os, sys, urllib.request, urllib.error
from pathlib import Path


def run():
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
    from django.apps import apps
    from django.conf import settings
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    db = settings.DATABASES["default"]
    assert db["HOST"].endswith(".rds.amazonaws.com") and db["NAME"] == "amaris_web_staging", "database"
    assert not settings.SUPABASE_PROJECT_REF and settings.AWS_RDS_DATABASE_HOST == db["HOST"] and settings.SUPABASE_URL
    assert not settings.AMARIS_MATH_TUTOR_ENABLED, "tutor"
    assert os.getenv("PAYSTACK_ENABLED", "false").strip().lower() != "true", "paystack"
    from django.urls import reverse
    reverse("live-class-checkout-resume", kwargs={"reference": "x"})
    from django.core.files.base import ContentFile
    from content.library_models import LibraryResource, library_upload_path
    from content.library_storage import RoutedLibraryStorage
    store, name = RoutedLibraryStorage(), library_upload_path(None, "check.pdf")
    assert name.startswith("tutor-library/v1/"), "library route"
    name = store.save(name, ContentFile(b"%PDF-1.4 check"))
    try:
        with store.open(name) as f:
            assert f.read() == b"%PDF-1.4 check", "library read"
        assert store.size(name) == 14, "library size"
    finally:
        store.delete(name)
    old = LibraryResource.objects.exclude(file__startswith="tutor-library/").first()
    if old:
        with old.file.open("rb") as f:
            assert f.read(8), "existing library file"
    with connection.cursor() as c:
        c.execute("select ssl from pg_stat_ssl where pid=pg_backend_pid()")
        assert c.fetchone()[0], "TLS"
        c.execute("select count(*) from pg_tables where schemaname='public' and tableowner<>current_user")
        assert c.fetchone()[0] == 0, "owner"
    e = MigrationExecutor(connection)
    assert not [m for m, _ in e.migration_plan(e.loader.graph.leaf_nodes()) if m.app_label != "assistant_history"], "migrations"
    for m in apps.get_models():
        if m._meta.managed and m._meta.app_label not in ("assistant_history", "celery_history"):
            list(m._default_manager.using("default").all()[:3])

    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a):
            return None
    for path, ok in (("/health/live/", {200}), ("/health/ready/", {200}), ("/login", {200}), ("/courses", {200}), ("/admin/login/", {200}), ("/dashboard", {200, 302, 303, 307, 308})):
        r = urllib.request.Request("http://127.0.0.1:8080" + path, headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"})
        try:
            code = urllib.request.build_opener(Stay).open(r, timeout=8).status
        except urllib.error.HTTPError as x:
            code = x.code
        assert code in ok, f"page {path} {code}"
    print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_OK")


try:
    run()
except Exception as x:
    import traceback
    line = traceback.extract_tb(x.__traceback__)[-1].lineno
    print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_FAILED", type(x).__name__, "line", line)
    raise SystemExit(1)
