# Creates the private live RDS server (Bethuel, 2026-12-23: "move it now") and a short-lived helper to reach it.
set -euo pipefail
out() { aws cloudformation describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
VPC=$(out amaris-production-foundation VpcId); A=$(out amaris-production-foundation PrivateSubnetA); B=$(out amaris-production-foundation PrivateSubnetB); PUB=$(out amaris-production-foundation PublicSubnetA)
APP=$(out amaris-production-runtime ApplicationSecurityGroup)
aws cloudformation deploy --stack-name amaris-production-database --template-file deploy/aws/production/database.json --no-fail-on-empty-changeset \
  --parameter-overrides VpcId=$VPC PrivateSubnetA=$A PrivateSubnetB=$B ApplicationSecurityGroup=$APP --tags Project=Amaris Environment=production >/tmp/cfn.log 2>&1 &
CFN=$!
N=amaris-rds-load-temporary; T="Key=Name,Value=$N"
aws iam create-role --role-name $N --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
aws iam attach-role-policy --role-name $N --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
aws iam create-instance-profile --instance-profile-name $N >/dev/null; aws iam add-role-to-instance-profile --instance-profile-name $N --role-name $N
SG=$(aws ec2 create-security-group --group-name $N --description "Temporary: load the live database" --vpc-id $VPC --query GroupId --output text)
AMI=$(aws ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64 --query Parameter.Value --output text)
sleep 12
for TYPE in t4g.nano t4g.micro t4g.small t4g.nano t4g.micro; do ID=$(aws ec2 run-instances --image-id $AMI --instance-type $TYPE --iam-instance-profile Name=$N --metadata-options HttpTokens=required \
  --network-interfaces "DeviceIndex=0,SubnetId=$PUB,Groups=$SG,AssociatePublicIpAddress=true" --tag-specifications "ResourceType=instance,Tags=[{$T}]" --query 'Instances[0].InstanceId' --output text 2>/tmp/run.err) && break; sleep 8; done
test -n "${ID:-}" || { grep -oE 'An error occurred \(\w+\)' /tmp/run.err; exit 1; }
echo "MOVE helper started"
wait $CFN || { aws cloudformation describe-stack-events --stack-name amaris-production-database --query "StackEvents[?contains(ResourceStatus,'FAILED')].[LogicalResourceId,ResourceStatusReason]" --output text | sed -E 's/[0-9]{12}/ACCOUNT/g' | cut -c1-300 | sed 's/^/MOVE /'; exit 1; }
echo "MOVE live RDS server is ready"
DB=$(out amaris-production-database DatabaseSecurityGroup)
aws ec2 authorize-security-group-ingress --group-id $DB --ip-permissions "IpProtocol=tcp,FromPort=5432,ToPort=5432,UserIdGroupPairs=[{GroupId=$SG}]" >/dev/null
curl -fsS -o /tmp/smp.deb https://s3.amazonaws.com/session-manager-downloads/plugin/latest/ubuntu_64bit/session-manager-plugin.deb; sudo dpkg -i /tmp/smp.deb >/dev/null
RDS=$(aws rds describe-db-instances --db-instance-identifier amaris-production-postgres --query 'DBInstances[0].Endpoint.Address' --output text)
echo "::add-mask::$RDS"
for n in $(seq 20); do [ "$(aws ssm describe-instance-information --filters Key=InstanceIds,Values=$ID --query 'InstanceInformationList[0].PingStatus' --output text)" = Online ] && break; sleep 5; done
nohup aws ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters "host=$RDS,portNumber=5432,localPortNumber=6543" >/tmp/tunnel.log 2>&1 &
for _ in $(seq 30); do (echo > /dev/tcp/127.0.0.1/6543) 2>/dev/null && { echo "TUNNEL open"; exit 0; }; sleep 1; done
echo "TUNNEL failed"; exit 1
