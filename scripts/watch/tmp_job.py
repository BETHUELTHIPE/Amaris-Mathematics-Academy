import sys, datetime, re, collections, boto3
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out,flush=True)
U=datetime.timezone.utc; now=datetime.datetime.now(U); st=now-datetime.timedelta(days=7)
C=boto3.client("cloudwatch"); L=boto3.client("logs")
def m(ns,n,dim,stat="Sum",per=86400//2):
    r=C.get_metric_statistics(Namespace=ns,MetricName=n,Dimensions=dim,StartTime=st,EndTime=now,Period=per,Statistics=[stat])["Datapoints"]
    return [int(x[stat]) for x in sorted(r,key=lambda x:x["Timestamp"])]
f=[{"Name":"FunctionName","Value":"amaris-mathematics-academy-staging-log-archive"}]
P("invocations/12h",m("AWS/Lambda","Invocations",f)); P("max ms",m("AWS/Lambda","Duration",f,"Maximum"))
groups=[]
for p in L.get_paginator("describe_log_groups").paginate():
    for g in p["logGroups"]:
        n=g["logGroupName"]; s=[x["destinationArn"].split(":")[-1] for x in L.describe_subscription_filters(logGroupName=n)["subscriptionFilters"]]
        ev=m("AWS/Logs","IncomingLogEvents",[{"Name":"LogGroupName","Value":n}])
        if sum(ev)>200: P(n,"-> "+",".join(s) if s else "","events/12h",ev,"MB",g["storedBytes"]//10**6)
        if s and sum(ev)>200: groups.append(n)
for g in groups:
    for day in (3,0):
        e=now-datetime.timedelta(days=day); a=e-datetime.timedelta(minutes=20); c=collections.Counter(); s=collections.Counter()
        for p in L.get_paginator("filter_log_events").paginate(logGroupName=g,startTime=int(a.timestamp()*1000),endTime=int(e.timestamp()*1000),PaginationConfig={"MaxItems":6000}):
            for x in p["events"]:
                s[re.sub(r"[/-]?[0-9a-f]{12,}.*","",x["logStreamName"])]+=1; c[re.sub(r"[0-9a-f-]{20,}|\d+","#",x["message"])[:150]]+=1
        P("==",g,"days ago",day,sum(c.values()),dict(s))
        for k,v in c.most_common(12): P("  ",v,k)
