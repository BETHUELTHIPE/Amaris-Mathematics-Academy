"""TEMPORARY: a private, versioned bucket for staging Library files, and the website's right to use only its library folder."""
import json, os
import boto3
from botocore.exceptions import ClientError
R, ACCOUNT, PREFIX = "eu-north-1", "110156539003", "tutor-library/v1/"
NAME = f"amaris-staging-tutor-library-{ACCOUNT}"
c = lambda n: boto3.client(n, region_name=R)
sts, s3, iam, ecs = c("sts"), c("s3"), c("iam"), c("ecs")
assert sts.get_caller_identity()["Account"] == ACCOUNT
print("::add-mask::" + NAME)
try:
    s3.head_bucket(Bucket=NAME, ExpectedBucketOwner=ACCOUNT)
except ClientError as e:
    assert e.response["Error"]["Code"] == "404", "bucket name is not free"
    s3.create_bucket(Bucket=NAME, CreateBucketConfiguration={"LocationConstraint": R}, ObjectOwnership="BucketOwnerEnforced")
s3.put_public_access_block(Bucket=NAME, PublicAccessBlockConfiguration=dict.fromkeys(("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"), True))
s3.put_bucket_versioning(Bucket=NAME, VersioningConfiguration={"Status": "Enabled"})
s3.put_bucket_encryption(Bucket=NAME, ServerSideEncryptionConfiguration={"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
arn = f"arn:aws:s3:::{NAME}"
s3.put_bucket_policy(Bucket=NAME, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{"Sid": "HttpsOnly", "Effect": "Deny", "Principal": "*",
    "Action": "s3:*", "Resource": [arn, arn + "/*"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}))
s3.put_bucket_tagging(Bucket=NAME, Tagging={"TagSet": [{"Key": "Environment", "Value": "staging"}, {"Key": "Purpose", "Value": "library-files"}]})
svc, = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"]
role = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]["taskRoleArn"].rsplit("/", 1)[-1]
iam.put_role_policy(RoleName=role, PolicyName="staging-library-files", PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [
    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], "Resource": f"{arn}/{PREFIX}*"},
    {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": arn, "Condition": {"StringLike": {"s3:prefix": PREFIX + "*"}}}]}))
print("BUCKET READY private", all(s3.get_public_access_block(Bucket=NAME)["PublicAccessBlockConfiguration"].values()), "versions", s3.get_bucket_versioning(Bucket=NAME)["Status"])
open(os.environ["GITHUB_ENV"], "a").write(f"LIBRARY_BUCKET={NAME}\n")
