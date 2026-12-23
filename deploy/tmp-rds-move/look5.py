"""TEMPORARY, look-only: where the live site's RDS server should go. Prints no hosts, accounts or values."""
import json, re
from urllib.parse import urlsplit
import boto3
R = "eu-north-1"; a = lambda n: boto3.client(n, region_name=R)
say = lambda *x: print("LOOK", *[re.sub(r"\b\d{12}\b", "ACCOUNT", str(i)) for i in x], flush=True)
ec2, rds, ssm, s3 = a("ec2"), a("rds"), a("ssm"), a("s3")
nm = lambda t: next((x["Value"] for x in t.get("Tags", []) if x["Key"] == "Name"), "?")
for v in ec2.describe_vpcs()["Vpcs"]: say("VPC", v["VpcId"], nm(v), v["CidrBlock"], v["IsDefault"])
for s in ec2.describe_subnets()["Subnets"]: say("SUBNET", s["SubnetId"], nm(s), s["VpcId"], s["AvailabilityZone"], s["MapPublicIpOnLaunch"])
for g in ec2.describe_security_groups()["SecurityGroups"]:
    if "prod" in (g["GroupName"] + nm(g)).lower() or "rds" in g["GroupName"]: say("GROUP", g["GroupId"], g["GroupName"], g["VpcId"], [(p.get("FromPort"), [x["GroupId"] for x in p["UserIdGroupPairs"]], len(p["IpRanges"])) for p in g["IpPermissions"]])
for g in rds.describe_db_subnet_groups()["DBSubnetGroups"]: say("DBSUBNETS", g["DBSubnetGroupName"], g["VpcId"], [(s["SubnetIdentifier"], s["SubnetAvailabilityZone"]["Name"]) for s in g["Subnets"]])
d = rds.describe_db_instances()["DBInstances"][0]
say("PATTERN", d["DBInstanceIdentifier"], d["DBSubnetGroup"]["DBSubnetGroupName"], [p["DBParameterGroupName"] for p in d["DBParameterGroups"]], d["EngineVersion"])
cf = a("cloudformation")
for s in cf.describe_stacks()["Stacks"]:
    if "prod" in s["StackName"]: say("STACK", s["StackName"], s["StackStatus"], [(o["OutputKey"], o["OutputValue"][:60]) for o in s.get("Outputs", []) if "arn" not in o["OutputValue"]], [(p["ParameterKey"], p["ParameterValue"][:60]) for p in s.get("Parameters", []) if re.search("Vpc|Subnet|Enable|Group", p["ParameterKey"])])
v = ssm.get_parameter(Name="/amaris/production/database-url", WithDecryption=True)["Parameter"]; u = urlsplit(v["Value"])
say("LIVE DATABASE SETTING", v["Type"], v["Version"], str(v["LastModifiedDate"])[:10], u.scheme, "supabase" if "supabase" in (u.hostname or "") else "rds" if "rds" in (u.hostname or "") else "other/none", u.path)
acct = a("sts").get_caller_identity()["Account"]; b = f"amaris-production-db-recovery-{acct}-{R}"
for o in s3.list_objects_v2(Bucket=b, ExpectedBucketOwner=acct).get("Contents", []): say("BACKUP", o["Key"], o["Size"], str(o["LastModified"])[:16], s3.get_object_tagging(Bucket=b, Key=o["Key"])["TagSet"])
