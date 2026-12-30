import sys, datetime, re, boto3
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out,flush=True)
D=datetime.datetime; U=datetime.timezone.utc
E=boto3.client("ecs"); L=boto3.client("logs"); C=boto3.client("cloudwatch")
c="amaris-ecs-staging"; n="amaris-staging-private-native-monitors-v1"
s=E.describe_services(cluster=c,services=[n])["services"][0]
d=E.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
groups=set()
for b in d["containerDefinitions"]:
    o=(b.get("logConfiguration") or {}).get("options",{}); groups.add(o.get("awslogs-group"))
    P(b["name"],"ess",b.get("essential"),"mem",b.get("memory"),b.get("memoryReservation"),"health",b.get("healthCheck"),"log",o.get("awslogs-group"),o.get("awslogs-stream-prefix"),"restart",b.get("restartPolicy"),"cmd",re.sub(r"://[^@ ]*@","://***@",str(b.get("command")))[:300])
for e in s["events"][:60]:
    if "steady" not in e["message"]: P(e["createdAt"],e["message"][:200])
mid=lambda *a:D(*a,tzinfo=U)
for t in (mid(2026,12,29,7,57),mid(2026,12,29,22,38)):
    P("=====",t)
    a=t-datetime.timedelta(minutes=6); b=t+datetime.timedelta(minutes=3)
    for g in groups-{None}:
        try:
            ev=[e for p in L.get_paginator("filter_log_events").paginate(logGroupName=g,startTime=int(a.timestamp()*1000),endTime=int(b.timestamp()*1000),PaginationConfig={"MaxItems":4000}) for e in p["events"] if re.search("flower|grafana|prometheus|monitor|proxy|relay|valkey|tunnel",e["logStreamName"])]
        except Exception as x: P(g,x); continue
        by={}
        for e in ev: by.setdefault(e["logStreamName"],[]).append(e)
        for k,v in by.items():
            P("--",k,len(v))
            v=[e for e in v if not re.search(r"level=(info|INFO)|GET /",e["message"])] 
            for e in v[-40:]: P(D.fromtimestamp(e["timestamp"]/1000,U).strftime("%H:%M:%S"),re.sub(r"://[^@ ]*@","://***@",e["message"])[:300])
for m in ("MemoryUtilization","CPUUtilization"):
    r=C.get_metric_statistics(Namespace="AWS/ECS",MetricName=m,Dimensions=[{"Name":"ClusterName","Value":c},{"Name":"ServiceName","Value":n}],StartTime=mid(2026,12,28,0),EndTime=D.now(U),Period=7200,Statistics=["Maximum"])["Datapoints"]
    P(m,[(x["Timestamp"].strftime("%d %H"),round(x["Maximum"],1)) for x in sorted(r,key=lambda x:x["Timestamp"])])
