"""TEMPORARY, look-only: did the older video requests get a notice while the scheduler ran, and what does its setup say?"""
import subprocess
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])
S = "amaris-staging-singleton-jobs"
s = ecs.describe_services(cluster=C, services=[S])["services"][0]
say("SERVICE", s["taskDefinition"], s["desiredCount"], s["runningCount"], s["pendingCount"])
fam = "amaris-ecs-staging-singleton-jobs"
import difflib
def entry(rev): return {c["name"]: (" ".join(c["entryPoint"]), c["image"]) for c in ecs.describe_task_definition(taskDefinition=f"{fam}:{rev}")["taskDefinition"]["containerDefinitions"]}
for rev, box in ((18, "celery-beat"), (21, "celery-worker")):
    t = entry(rev)[box][0]; i = t.find("AMARIS_CELERY_CONFIG")
    say("CONFIG", rev, box); print("\n".join("LOOK    " + clean(l) for l in t[i:].splitlines()[:45]), flush=True)
run("amaris-web-staging-stateless", "backend", ENV.split("from amaris_cms.celery import app")[0] + '''
from django.apps import apps
g=lambda n: apps.get_model("content",n)
for v in g("VideoRequest").objects.select_related("student").order_by("created_at"):
    e=v.student.email; d=e.split("@")[-1]
    kind="PR625 test" if "+pr625" in e else "example address" if d.endswith((".test",".invalid",".example","example.com","example.org")) else "plus alias" if "+" in e else "plain address"
    print("OUT video",str(v.created_at)[:16],v.status,kind,"test-like name" if any(w in (v.student.first_name+v.student.last_name+v.topic).lower() for w in ("test","qa","sandbox","synthetic","demo")) else "",{f.name:str(getattr(v,f.name))[:19] for f in v._meta.fields if f.name.endswith("_sent_at") and getattr(v,f.name)})
import datetime as dt
from django.utils import timezone
since=timezone.now()-dt.timedelta(minutes=45)
for n in ("LiveClassBooking","TutorApplication","TutorPersonnelRecord","TutorPayout","NotificationOutbox"):
    M=g(n)
    for f in M._meta.fields:
        if f.name.endswith("_sent_at"): print("OUT",n,f.name,"in last 45 min",M.objects.filter(**{f.name+"__gte":since}).count())
''')
