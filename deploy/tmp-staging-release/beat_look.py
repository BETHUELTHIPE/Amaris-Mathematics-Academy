"""TEMPORARY, look-only: the scheduler setup staging had before 12 December, and what would be sent once it is back."""
import json
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])
S = "amaris-staging-singleton-jobs"
s = ecs.describe_services(cluster=C, services=[S])["services"][0]
now = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
short = lambda c: {k: c.get(k) for k in ("name", "command", "entryPoint", "memory", "memoryReservation", "cpu", "essential", "healthCheck", "dependsOn", "mountPoints", "restartPolicy")}
say("SERVICE", now["family"], now["revision"], now["networkMode"], "task cpu/memory", now.get("cpu"), now.get("memory"), s["deploymentConfiguration"], s["launchType"] if "launchType" in s else s.get("capacityProviderStrategy"))
for c in now["containerDefinitions"]: say("NOW", json.dumps(short(c)))
say("VOLUMES", now["volumes"])
for a in ecs.get_paginator("list_task_definitions").paginate(familyPrefix=now["family"], sort="DESC").build_full_result()["taskDefinitionArns"]:
    d = ecs.describe_task_definition(taskDefinition=a)["taskDefinition"]
    b = [c for c in d["containerDefinitions"] if "beat" in c["name"]]
    if b:
        say("OLD", d["revision"], str(d.get("registeredAt"))[:16], json.dumps(short(b[0])), "secrets", sorted(e["name"] for e in b[0].get("secrets", [])), "volumes", d["volumes"]); break
WORK = ENV.split("from amaris_cms.celery import app")[0].replace('b"gunicorn"', 'b"celery"') + '''
import staging_celery
from pathlib import Path as P
print("OUT schedule", sorted(staging_celery.app.conf.beat_schedule))
print("OUT file", staging_celery.__file__, [l for l in P(staging_celery.__file__).read_text().splitlines() if "beat" in l or "deliver" in l][:12])
from django.apps import apps
from django.db.models import Q
from django.utils import timezone
g=lambda n: apps.get_model("content",n)
V=g("VideoRequest").objects
print("OUT video notices waiting", V.filter(Q(status="queued",confirmation_sent_at=None)|Q(status="queued",position_one_sent_at=None)|Q(status="recording",recording_sent_at=None)|Q(status="ready",ready_notification_sent_at=None)).count())
print("OUT outbox queued", g("NotificationOutbox").objects.filter(status="queued").count())
B=g("LiveClassBooking").objects.filter(status="confirmed")
print("OUT bookings waiting", B.filter(Q(confirmation_sent_at=None)|Q(tutor_confirmation_sent_at=None)|Q(admin_confirmation_sent_at=None)).count(), "starting within a day", B.filter(slot__starts_at__gt=timezone.now(),slot__starts_at__lt=timezone.now()+timezone.timedelta(days=1)).count())
A=g("TutorApplication").objects; print("OUT applications waiting", A.filter(acknowledgement_sent_at=None).count(), A.filter(admin_notice_sent_at=None).count())
for n in ("TutorPayout","TutorPersonnelRecord"): print("OUT",n,g(n).objects.count())
print("OUT payments", {s:g("Payment").objects.filter(status=s).count() for s in ("pending","paid")})
'''
run(S, "celery-worker", WORK)
