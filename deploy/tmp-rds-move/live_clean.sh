# Removes only the temporary helper made by live_create.sh. The live RDS server stays.
N=amaris-rds-load-temporary
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=$N --query 'SecurityGroups[0].GroupId' --output text)
DB=$(aws cloudformation describe-stacks --stack-name amaris-production-database --query "Stacks[0].Outputs[?OutputKey=='DatabaseSecurityGroup'].OutputValue" --output text 2>/dev/null)
[ -n "$DB" ] && [ "$SG" != None ] && aws ec2 revoke-security-group-ingress --group-id $DB --ip-permissions "IpProtocol=tcp,FromPort=5432,ToPort=5432,UserIdGroupPairs=[{GroupId=$SG}]" >/dev/null 2>&1
ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=$N Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text)
[ -n "$ID" ] && aws ec2 terminate-instances --instance-ids $ID >/dev/null && aws ec2 wait instance-terminated --instance-ids $ID
[ "$SG" != None ] && aws ec2 delete-security-group --group-id $SG >/dev/null
aws iam remove-role-from-instance-profile --instance-profile-name $N --role-name $N; aws iam delete-instance-profile --instance-profile-name $N
aws iam detach-role-policy --role-name $N --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore; aws iam delete-role --role-name $N
echo "MOVE helper left: servers $(aws ec2 describe-instances --filters Name=tag:Name,Values=$N Name=instance-state-name,Values=pending,running,stopped --query 'length(Reservations)') groups $(aws ec2 describe-security-groups --filters Name=group-name,Values=$N --query 'length(SecurityGroups)') role $(aws iam get-role --role-name $N >/dev/null 2>&1 && echo yes || echo no)"
echo "MOVE who may reach the live database: $(aws ec2 describe-security-groups --group-ids $DB --query 'SecurityGroups[0].IpPermissions[].UserIdGroupPairs[].GroupId' --output text | wc -w) group(s)"
