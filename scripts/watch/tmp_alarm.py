import boto3, datetime as d, re, sys, collections
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out)
now=d.datetime.now(d.timezone.utc); cw=boto3.client("cloudwatch"); L=boto3.client("logs")
for a in cw.describe_alarms(AlarmNamePrefix="amaris-staging-log-bugs")["MetricAlarms"]:
    P(a["AlarmName"],a["StateValue"],a["StateUpdatedTimestamp"],a["StateReason"][:300],a.get("MetricName"),a.get("Namespace"),a.get("Threshold"),a.get("Period"))
    if not a.get("MetricName"): P(a.get("Metrics")); continue
    for h in cw.describe_alarm_history(AlarmName=a["AlarmName"],HistoryItemType="StateUpdate",MaxRecords=10)["AlarmHistoryItems"]: P("  ",h["Timestamp"],h["HistorySummary"])
    for f in L.describe_metric_filters(metricName=a["MetricName"],metricNamespace=a["Namespace"])["metricFilters"]:
        P("FILTER",f["logGroupName"],f["filterPattern"])
        c=collections.Counter(); first={}
        for page in L.get_paginator("filter_log_events").paginate(logGroupName=f["logGroupName"],startTime=int((now-d.timedelta(minutes=90)).timestamp()*1000),filterPattern=f["filterPattern"],PaginationConfig={"MaxItems":3000}):
            for e in page["events"]:
                k=e["logStreamName"][:45]+" | "+re.sub(r"[0-9a-f]{8,}|\d+","#",e["message"])[:700]
                c[k]+=1; first.setdefault(k,d.datetime.fromtimestamp(e["timestamp"]/1000,d.timezone.utc).strftime("%H:%M:%S"))
        P(sum(c.values()),"lines")
        for k,v in c.most_common(12): P(v,"first",first[k],k)
