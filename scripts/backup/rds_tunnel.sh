#!/usr/bin/env bash
# Open a private path from this job to the staging RDS database on 127.0.0.1:6543. Changes nothing on the servers.
# Writes open=false for later steps when staging is switched off, because nothing new is stored then.
set -euo pipefail
host=$(aws ec2 describe-instances --query 'Reservations[].Instances[].InstanceId' --output text \
  --filters Name=tag:Name,Values=amaris-ecs-staging-public-16gib Name=instance-state-name,Values=running)
if [ -z "$host" ]; then
  echo "::notice::Staging is switched off, so its RDS database was not backed up."
  echo "open=false" >> "$GITHUB_OUTPUT"
  exit 0
fi
database=$(aws rds describe-db-instances --db-instance-identifier amaris-staging-postgres-secondary \
  --query 'DBInstances[0].Endpoint.Address' --output text)
echo "::add-mask::$host"
echo "::add-mask::$database"
plugin=https://s3.amazonaws.com/session-manager-downloads/plugin/latest/ubuntu_64bit/session-manager-plugin.deb
curl -fsS --retry 3 -o "$RUNNER_TEMP/plugin.deb" "$plugin"
sudo dpkg -i "$RUNNER_TEMP/plugin.deb" >/dev/null
nohup aws ssm start-session --target "$host" --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters "host=$database,portNumber=5432,localPortNumber=6543" >"$RUNNER_TEMP/tunnel.log" 2>&1 &
for _ in $(seq 30); do
  if (echo > /dev/tcp/127.0.0.1/6543) 2>/dev/null; then
    echo "open=true" >> "$GITHUB_OUTPUT"
    exit 0
  fi
  sleep 1
done
echo "BLOCKED: the path to the RDS database did not open"
exit 1
