"""TEMPORARY: runs in the staging website container. Prints outcomes only, never addresses."""
import json, os, re, sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from content.models import ContactEnquiry
mode, run = sys.argv[1:3]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
address = f"{name.split('+')[0]}+enquirytest{run}@{domain}"
rows = ContactEnquiry.objects.filter(email=address)
hide = lambda t: re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", t)
if mode == "address":
    out = {"address": address}
else:
    if mode == "finish":
        for row in rows:
            row.status = "resolved"
            row.admin_notes = (row.admin_notes + "\n\nTest enquiry sent by Claude to check Amaris AI replies.").strip()
            row.save(update_fields=["status", "admin_notes", "updated_at"])
    out = [{"id": r.pk, "status": r.status, "reply": r.ai_reply_status, "attempts": r.ai_reply_attempts,
            "text": hide(r.ai_reply_text), "notes": hide(r.admin_notes)[-400:]} for r in rows]
print("ACCEPT " + json.dumps(out))
