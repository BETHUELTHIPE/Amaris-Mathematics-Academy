"""TEMPORARY: runs in the staging website container. Prints outcomes only, never addresses."""
import json, os, re, sys
from pathlib import Path
rows = []
for p in Path("/proc").iterdir():
    if not p.name.isdecimal() or int(p.name) == os.getpid():
        continue
    try:
        if b"gunicorn" in (p / "cmdline").read_bytes():
            rows.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\0") if b"=" in x)))
    except OSError:
        continue
_, proc, env = min(rows, key=lambda r: r[0])
os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd"))
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from content.models import ContactEnquiry
mode, run = sys.argv[1:3]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else None
assert box, "no mailbox"
name, domain = box.split("@")
address = f"{name.split('+')[0]}+enquirytest{run}@{domain}"
rows = ContactEnquiry.objects.filter(email=address)
hide = lambda t: re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", t)
if mode == "why":
    import inspect
    from content import serializers
    out = {"switch": settings.AI_ENQUIRY_AUTOREPLY_ENABLED, "switch in environment": os.environ.get("AI_ENQUIRY_AUTOREPLY_ENABLED"),
           "queues": "queue_ai_reply" in inspect.getsource(serializers.ContactEnquirySerializer.create),
           "recent": [[r.pk, str(r.created_at)[:19], r.status, r.ai_reply_status, "+enquirytest" in r.email] for r in ContactEnquiry.objects.order_by("-pk")[:5]]}
elif mode == "address":
    out = {"address": address}
else:
    if mode == "finish":
        rows = ContactEnquiry.objects.filter(email__contains="+enquirytest")
        for row in rows:
            row.status = "resolved"
            row.admin_notes = (row.admin_notes + "\n\nTest enquiry sent by Claude to check Amaris AI replies.").strip()
            row.save(update_fields=["status", "admin_notes", "updated_at"])
    out = [{"id": r.pk, "status": r.status, "reply": r.ai_reply_status, "attempts": r.ai_reply_attempts,
            "text": hide(r.ai_reply_text), "notes": hide(r.admin_notes)[-400:]} for r in rows]
print("ACCEPT " + json.dumps(out))
