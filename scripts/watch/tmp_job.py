import boto3, sys, time
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out)
L=boto3.client("logs"); g="/ecs/amaris-staging/monitored-apps-v1"
f=lambda **k:[e for p in L.get_paginator("filter_log_events").paginate(logGroupName=g,**k) for e in p["events"]]
for e in f(startTime=int((time.time()-7*3600)*1000),filterPattern="Traceback"):
    t=e["timestamp"]; P("=====",time.strftime("%H:%M:%S",time.gmtime(t/1000)),e["logStreamName"])
    for x in f(logStreamNames=[e["logStreamName"]],startTime=t-4000,endTime=t+3000)[:120]:
        P(time.strftime("%H:%M:%S",time.gmtime(x["timestamp"]/1000)),x["message"][:260])
