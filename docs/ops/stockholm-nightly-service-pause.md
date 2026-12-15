# Stockholm staging nightly service pause

Requested window: 21:00–10:00 Africa/Johannesburg every day. Staging only. No destructive resource deletion and no daytime database stop. The daytime web idle policy is separate.

## Inventory and exclusions

The read-only Stockholm inventory found one available single-AZ PostgreSQL RDS instance with a staging name, no replicas, and no cluster membership. It is a candidate, not yet proven dedicated to overnight-stoppable workloads. It found no managed or serverless ElastiCache in the same staging VPC, one active public ALB and no managed NAT Gateway. Internet egress uses an EC2 NAT host; do not interrupt that route at this stage. Airflow, a relay, native monitoring, a school upload worker, the singleton worker, and the website are on EC2. Stopping their ECS tasks only saves EC2 compute if the corresponding host can safely be stopped.

Keep S3, ECR, volumes and backups; they cannot be paused to stop storage charges. Keep ALB and Elastic IPs in place rather than deleting them and breaking staging access or recovery. Keep independent restart, logging and alerting paths available.

## Nighttime / morning gates

1. Verify RDS ownership tags, backup/restoration and an exact DB identifier. Map the web, worker, scheduler, Airflow and reporting consumers, including any cross-environment clients. Block if the DB is shared or a pending/running job needs it overnight. Inventory scheduled work due before 10:00; preserve it unless the owner approves changing it.
2. Only then rehearse on AWS Stockholm staging: block new staging work, drain in-flight requests and jobs, record exact affected services and counts, and pause selected staging consumers before requesting an RDS stop. Skip any shutdown on incomplete evidence. Record whether RDS genuinely reaches stopped; do not assume an accepted call stops billing immediately.
3. Start RDS before web and workers, allowing measured time for PostgreSQL to accept connections before 10:00. Restore the same web/worker counts and require database, queue, HTTPS and signed-in smoke checks before restoring the scheduler. If startup fails, alert outside staging, retain the recovery state, and keep retries bounded.
4. Only enable automation after the off/on rehearsal and independent wake are verified. Confirm timestamps in CloudWatch, compare compute hours on the affected resources, and report storage/backup/network charges separately. No production permissions or broad delete rights.
