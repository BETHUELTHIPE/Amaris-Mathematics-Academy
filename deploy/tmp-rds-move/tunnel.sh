# Opens a private, encrypted path from this job to the RDS database on localhost:6543. Nothing on the servers changes.
set -euo pipefail
curl -fsS -o /tmp/smp.deb https://s3.amazonaws.com/session-manager-downloads/plugin/latest/ubuntu_64bit/session-manager-plugin.deb
sudo dpkg -i /tmp/smp.deb >/dev/null
HOST=$(aws ec2 describe-instances --filters Name=tag:Name,Values=amaris-ecs-staging-public-16gib Name=instance-state-name,Values=running --query 'Reservations[].Instances[].InstanceId' --output text)
RDS=$(aws rds describe-db-instances --db-instance-identifier amaris-staging-postgres-secondary --query 'DBInstances[0].Endpoint.Address' --output text)
echo "::add-mask::$HOST"; echo "::add-mask::$RDS"
nohup aws ssm start-session --target "$HOST" --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters "host=$RDS,portNumber=5432,localPortNumber=6543" >/tmp/tunnel.log 2>&1 &
for _ in $(seq 30); do (echo > /dev/tcp/127.0.0.1/6543) 2>/dev/null && { echo "TUNNEL open"; exit 0; }; sleep 1; done
echo "TUNNEL failed"; grep -oE "AccessDenied\w*|TargetNotConnected|not authorized" /tmp/tunnel.log | head -3; exit 1
