import sys, time, boto3
out=open(sys.argv[1],"w")
sys.path.insert(0,"deploy/aws")
import staging_monitoring as m
ec2=boto3.client("ec2"); ssm=boto3.client("ssm")
(h,)=[i["InstanceId"] for r in ec2.describe_instances(Filters=[{"Name":"tag:Name","Values":[m.HOST_NAME]},{"Name":"instance-state-name","Values":["running"]}])["Reservations"] for i in r["Instances"]]
cmd=r'''date -u; docker stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.PIDs}}' | sed -E 's/^ecs-//' | cut -c1-150
echo == exited; for c in $(docker ps -aq --filter status=exited | head -30); do docker inspect -f '{{.Name}} code={{.State.ExitCode}} oom={{.State.OOMKilled}} start={{.State.StartedAt}} end={{.State.FinishedAt}} mem={{.HostConfig.Memory}}' $c; done | grep -i native-monitors
echo == flower log; for c in $(docker ps -aq --filter status=exited --filter name=flower | head -3); do docker logs --tail 8 $c 2>&1 | sed -E 's#://[^@ ]*@#://***@#g' | cut -c1-250; echo --; done
echo == kernel; journalctl -k --since '2026-12-26' --no-pager 2>/dev/null | grep -iE 'oom-kill|Killed process' | cut -c1-330 | tail -20
echo == procs; c=$(docker ps -q --filter name=flower | head -1); docker top $c -eo pid,rss,etime,args | cut -c1-120; docker exec $c pip list 2>/dev/null | grep -iE 'flower|celery|tornado|kombu|redis|prometheus'
'''
ok,o=m.shell(ssm,h,cmd,90); print(ok,o,file=out)
