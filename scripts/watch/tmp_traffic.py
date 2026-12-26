import boto3, datetime as d, re, sys, collections
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out)
now=d.datetime.now(d.timezone.utc); cw=boto3.client("cloudwatch"); logs=boto3.client("logs")
for m in ("RequestCount","HTTPCode_Target_4XX_Count","HTTPCode_ELB_4XX_Count","HTTPCode_ELB_3XX_Count"):
    for r in cw.list_metrics(Namespace="AWS/ApplicationELB",MetricName=m)["Metrics"]:
        if [x["Name"] for x in r["Dimensions"]] not in (["LoadBalancer"],["TargetGroup","LoadBalancer"]): continue
        pts=cw.get_metric_statistics(Namespace="AWS/ApplicationELB",MetricName=m,Dimensions=r["Dimensions"],StartTime=now-d.timedelta(hours=10),EndTime=now,Period=900,Statistics=["Sum"])["Datapoints"]
        if pts: P(m,[x["Value"][-45:] for x in r["Dimensions"]],[(f"{p['Timestamp']:%H:%M}",int(p["Sum"])) for p in sorted(pts,key=lambda p:p["Timestamp"])])
start=int((now-d.timedelta(hours=7)).timestamp()*1000)
for g in logs.describe_log_groups()["logGroups"]:
    n=g["logGroupName"]
    if "amaris" not in n.lower() and "ecs" not in n.lower() and "waf" not in n.lower(): continue
    if n.startswith("/aws/lambda"): continue
    c=collections.Counter(); total=0
    try:
        for page in logs.get_paginator("filter_log_events").paginate(logGroupName=n,startTime=start,PaginationConfig={"MaxItems":15000}):
            for e in page["events"]:
                total+=1; t=e["message"]
                if re.search(r"Not Found|Forbidden|Unauthorized|Bad Request|\b(400|401|403|404|405|429)\b|WARN",t):
                    c[re.sub(r"[0-9a-f]{8,}|\d{2,}(?!\b)","#",t)[:260]]+=1
    except Exception as x: P(n,type(x).__name__); continue
    P("##",n,total,"events;",sum(c.values()),"matching")
    for k,v in c.most_common(40): P(v,k)
