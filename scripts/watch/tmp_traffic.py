import boto3, datetime as d, re, sys, collections
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out)
now=d.datetime.now(d.timezone.utc); cw=boto3.client("cloudwatch"); logs=boto3.client("logs")
A=now-d.timedelta(hours=8); hot=[]
for m in ("RequestCount","HTTPCode_Target_4XX_Count"):
    for r in cw.list_metrics(Namespace="AWS/ApplicationELB",MetricName=m)["Metrics"]:
        if [x["Name"] for x in r["Dimensions"]]!=["LoadBalancer"]: continue
        pts=cw.get_metric_statistics(Namespace="AWS/ApplicationELB",MetricName=m,Dimensions=r["Dimensions"],StartTime=A,EndTime=now,Period=60,Statistics=["Sum"])["Datapoints"]
        b=[(p["Timestamp"],int(p["Sum"])) for p in sorted(pts,key=lambda p:p["Timestamp"]) if p["Sum"]>=10]
        P(m,[(f"{t:%H:%M}",n) for t,n in b])
        if "4XX" in m: hot+=[t for t,_ in b]
G="/amaris/mathematics-academy/staging"
for t in hot[:8]:
    c=collections.Counter(); s=collections.Counter()
    for page in logs.get_paginator("filter_log_events").paginate(logGroupName=G,startTime=int(t.timestamp()*1000)-5000,endTime=int(t.timestamp()*1000)+65000,PaginationConfig={"MaxItems":4000}):
        for e in page["events"]:
            s[e["logStreamName"][:50]]+=1
            if "ForkPool" in e["message"] or "MainProcess" in e["message"]: continue
            c[re.sub(r"[0-9a-f]{12,}|\d{4}-\d\d-\S+","#",e["message"])[:330]]+=1
    P("##",f"{t:%H:%M}",s.most_common(8))
    for k,v in c.most_common(45): P(v,k)
P(boto3.client("elbv2").describe_load_balancers()["LoadBalancers"].__len__(),"LBs")
