# Amaris staging EC2 idle stop

This optional Stockholm CloudFormation stack **stops**, never terminates, opted-in standalone EBS-backed EC2 instances. It is not an ECS scaler. Keep gateway/NAT, load-balancer targets, Auto Scaling/ECS/EKS hosts, databases, Celery/Airflow and any shared or stateful services excluded. Low CPU, no HTTP traffic, or missing metrics alone do not establish inactivity. There is no automatic restart.

## Report-only canary, then explicit activation

1. Inventory a disposable standalone staging instance and verify it is not a gateway, target, worker, scheduler or cluster host. Confirm its EBS data is safe, know how to restart it, and use EC2 stop protection or `AmarisKeepRunning` for any server that must stay up.
2. The workload owner must provide the idle signal. Publish one standard-resolution CloudWatch sample per UTC minute in `eu-north-1`: namespace `Amaris/Staging/IdleStop`, metric `DrainedAndIdle`, dimension `InstanceId` with the exact instance ID, and value `1` only after the machine has finished all jobs and closed admission to new work. Otherwise publish `0` or nothing. The workload must keep admission closed and stay safe to stop once it begins the idle signal. To resume work while the function is armed, disarm stopping first, then add `AmarisKeepRunning`; do not rely on delayed CloudWatch ingestion to prevent a race. Use a dedicated trusted publisher, constrain its IAM `cloudwatch:PutMetricData` permission to this namespace, and never emit `1` as a periodic dummy probe.
3. Tag the verified disposable instance `Environment=staging` and `AmarisIdleStop=enabled`. Set `InstanceAllowlist` to its ID. Deploy the template in report-only mode first (`StopMode=false`); set `ScheduleEnabled=true` only after reviewing the change set. Both are off by default. A report-only Lambda does not have EC2 stop privileges. AWS may charge for custom CloudWatch metrics, Lambda and logs; nothing in this template creates new EC2 capacity.
4. Observe `idle_not_proven` with a missing or busy minute and `would_stop` only after all 30 one-minute buckets report drained and idle. The five-minute schedule and two-minute publishing allowance mean this is not an exact 30-minute timer. Check logs at `/aws/lambda/amaris-staging-idle-stop`. Do not arm until the protected-host exclusions and report-only checks pass.
5. With explicit stop approval for that disposable instance, set `StopMode=true` and verify EC2 reaches `stopped`, then manually start it and verify health. Do not expand to other hosts without checking their dependencies and trusted heartbeat integration. To disable, set both switches to false and remove the opt-in tag. Already stopped instances stay stopped; start them manually. EBS and other allocated resources can still incur charges.

The code requires a matching staging tag and explicit instance allowlist. It checks Auto Scaling and all ECS container-instance states directly, checks tags again before stopping, and allows at most one transition per invocation. An unavailable AWS check fails closed. The unit tests exercise exact inline Lambda code with no AWS API calls.

```bash
python3 -m unittest discover -s infra/staging-idle-stop -p 'test_*.py'
cfn-lint infra/staging-idle-stop/template.yml
```
