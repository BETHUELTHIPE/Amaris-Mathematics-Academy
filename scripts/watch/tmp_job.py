import boto3, sys, re, time
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out)
ecs=boto3.client("ecs"); L=boto3.client("logs"); c="amaris-ecs-staging"
s=ecs.describe_services(cluster=c,services=["amaris-staging-singleton-jobs"])["services"][0]
d=ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
for b in d["containerDefinitions"]: P(d["revision"],b["name"],[e["name"] for e in b["environment"] if e["name"].startswith("ACADEMY_MEDIA")])
arn=ecs.list_tasks(cluster=c,serviceName=s["serviceName"])["taskArns"]
start=ecs.describe_tasks(cluster=c,tasks=arn)["tasks"][0]["startedAt"]; P("started",start)
end=time.time()+330
while True:
    ev=[e for p in L.get_paginator("filter_log_events").paginate(logGroupName="/amaris/mathematics-academy/staging",startTime=int(start.timestamp()*1000),filterPattern='"expire_unpaid_video_requests"') for e in p["events"]]
    done=[e for e in ev if re.search("succeeded|raised",e["message"])]
    if len(done)>=2 or time.time()>end: break
    time.sleep(15)
for e in ev: P(time.strftime("%H:%M:%S",time.gmtime(e["timestamp"]/1000)),re.sub(r"\[[0-9a-f-]{36}\]","",e["message"])[:330])
for n in ('"raised unexpected"','Traceback'):
    P(n,sum(len(p["events"]) for p in L.get_paginator("filter_log_events").paginate(logGroupName="/amaris/mathematics-academy/staging",startTime=int(start.timestamp()*1000),filterPattern=n)))
for a in boto3.client("cloudwatch").describe_alarms(AlarmNamePrefix="amaris-staging-log-bugs-cc5")["MetricAlarms"]: P(a["StateValue"],a["StateUpdatedTimestamp"])
