"""TEMPORARY, look-only: why the worker does not send the confirmation emails. Worker logs are printed encrypted."""
import subprocess
src = open("deploy/tmp-staging-release/look.py").read()
exec(src.split("\nWEB = ")[0])
WEB = ENV.split("from amaris_cms.celery import app")[0] + '''
from amaris_cms.celery import app
from django.apps import apps
g=lambda n: apps.get_model("content",n)
for m in ("NotificationOutbox","LiveClassBooking"):
    for o in g(m).objects.order_by("-pk")[:2] if m=="NotificationOutbox" else g(m).objects.order_by("-created_at")[:2]:
        print("OUT",m,{f.name:str(getattr(o,f.name))[:160] for f in o._meta.fields if any(k in f.name for k in ("status","sent_at","error","attempt","next_","claim","created_at","lease","locked"))})
with app.connection_for_read(connect_timeout=5) as c:
    r=c.default_channel.client
    for k in sorted(r.scan_iter(count=500)):
        k=k.decode() if isinstance(k,bytes) else k; t=r.type(k); t=t.decode() if isinstance(t,bytes) else t
        if t=="list": print("OUT list",k,r.llen(k))
        elif k.startswith(("unacked","_kombu")): print("OUT",k,t, sorted(str(x)[:60] for x in r.smembers(k)) if t=="set" else "")
rep=app.control.inspect(timeout=4)
print("OUT queues",{ "w%d"%i:[q["name"] for q in v] for i,v in enumerate((rep.active_queues() or {}).values())})
print("OUT active",[[x["name"] for x in v] for v in (rep.active() or {}).values()])
print("OUT known tasks",[sorted(t for t in v if "live" in t or "notif" in t or "dispatch" in t) for v in (rep.registered() or {}).values()])
'''
run("amaris-web-staging-stateless", "backend", WEB)
d = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName="amaris-staging-singleton-jobs")["taskArns"])["tasks"][0]
defs = ecs.describe_task_definition(taskDefinition=d["taskDefinitionArn"])["taskDefinition"]["containerDefinitions"]
for c in defs: say("WORKER", c["name"], "command", c.get("command"), "settings", sorted(e["name"] for e in c.get("environment", [])), "secrets", sorted(e["name"] for e in c.get("secrets", [])))
host = hosts[d["containerInstanceArn"]]
for c in d["containers"]:
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"docker logs --tail 4000 {c['runtimeId']} 2>&1 | grep -vE 'Receiv|heartbeat' | cut -c1-260 | tail -c 20000"], "executionTimeout": ["50"]})["Command"]["CommandId"]
    for _ in range(18):
        time.sleep(3)
        try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist: continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
    enc = subprocess.run(["openssl", "smime", "-encrypt", "-binary", "-aes256", "-outform", "DER", "deploy/tmp-staging-release/shots.pem"], input=r["StandardOutputContent"].encode(), capture_output=True, check=True).stdout
    s = base64.b64encode(enc).decode()
    say("LOG", c["name"], r["Status"], len(r["StandardOutputContent"]))
    for i in range(0, len(s), 900): print("ENC", c["name"], s[i:i + 900], flush=True)
