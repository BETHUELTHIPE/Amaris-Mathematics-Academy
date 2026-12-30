import sys, datetime, collections
sys.path.insert(0,"scripts/watch")
import boto3
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out,flush=True)
D=datetime.datetime; U=datetime.timezone.utc
a=D(2026,12,28,19,0,tzinfo=U); b=D.now(U)
L=boto3.client("logs"); web="/ecs/amaris-staging/monitored-apps-v1"; job="/amaris/mathematics-academy/staging"
def look(g,pat):
    ev=[e for p in L.get_paginator("filter_log_events").paginate(logGroupName=g,startTime=int(a.timestamp()*1000),endTime=int(b.timestamp()*1000),filterPattern=pat,PaginationConfig={"MaxItems":2000}) for e in p["events"]]
    P("==",g[-12:],pat,len(ev))
    for e in ev[:12]: P(D.fromtimestamp(e["timestamp"]/1000,U).strftime("%d %H:%M"),e["message"][:250])
look(web,"?page_crashed ?Traceback ?CRITICAL ?SIGKILL ?DisallowedHost ?SuspiciousOperation")
look(web,"?admin_sign_in_failed ?admin_sign_in_blocked")
look(job,'"raised unexpected"')
C=boto3.client("cloudwatch"); n=0
for p in C.get_paginator("describe_alarm_history").paginate(HistoryItemType="StateUpdate",StartDate=a,EndDate=b):
    for h in p["AlarmHistoryItems"]:
        if "to ALARM" in h["HistorySummary"]: n+=1; P(h["Timestamp"].strftime("%d %H:%M"),h["AlarmName"],h["HistorySummary"])
P("alarms on:",n)
E=boto3.client("ecs")
for s in E.describe_services(cluster="amaris-ecs-staging",services=["amaris-web-staging-stateless","amaris-staging-singleton-jobs","amaris-staging-valkey-recovery","amaris-staging-private-native-monitors-v1","amaris-staging-airflow-private-relay"])["services"]:
    P("--",s["serviceName"])
    for e in s["events"][:100]:
        if e["createdAt"]>=a and "steady state" not in e["message"]: P(e["createdAt"].strftime("%d %H:%M"),e["message"][:200])
ct=boto3.client("cloudtrail"); 
for name in ("ConsoleLogin","CreateUser","CreateAccessKey","AttachUserPolicy","AuthorizeSecurityGroupIngress"):
    for p in ct.get_paginator("lookup_events").paginate(LookupAttributes=[{"AttributeKey":"EventName","AttributeValue":name}],StartTime=a,EndTime=b):
        for e in p["Events"]: P(name,e["EventTime"],e.get("Username"))
