"""TEMPORARY: the private staging bucket for live class recordings, its folder, and a test of the real upload rules."""
import json, sys, urllib.error, urllib.request
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
R, ACCOUNT, FOLDER = "eu-north-1", "110156539003", "live-class-recordings/"
NAME = f"amaris-staging-class-recordings-{ACCOUNT}"
assert boto3.client("sts", region_name=R).get_caller_identity()["Account"] == ACCOUNT
s3 = boto3.client("s3", region_name=R, endpoint_url=f"https://s3.{R}.amazonaws.com", config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
print("::add-mask::" + NAME)
try:
    s3.head_bucket(Bucket=NAME, ExpectedBucketOwner=ACCOUNT)
except ClientError as e:
    assert e.response["Error"]["Code"] == "404", "bucket name is not free"
    s3.create_bucket(Bucket=NAME, CreateBucketConfiguration={"LocationConstraint": R}, ObjectOwnership="BucketOwnerEnforced")
s3.put_public_access_block(Bucket=NAME, PublicAccessBlockConfiguration=dict.fromkeys(("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"), True))
s3.put_bucket_encryption(Bucket=NAME, ServerSideEncryptionConfiguration={"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
arn = f"arn:aws:s3:::{NAME}"
s3.put_bucket_policy(Bucket=NAME, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{"Sid": "HttpsOnly", "Effect": "Deny", "Principal": "*",
    "Action": "s3:*", "Resource": [arn, arn + "/*"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}))
s3.put_bucket_tagging(Bucket=NAME, Tagging={"TagSet": [{"Key": "Environment", "Value": "staging"}, {"Key": "Purpose", "Value": "class-recordings"}]})
s3.put_bucket_lifecycle_configuration(Bucket=NAME, LifecycleConfiguration={"Rules": [
    {"ID": "delete-after-12-months", "Status": "Enabled", "Filter": {"And": {"Prefix": FOLDER, "ObjectSizeGreaterThan": 0}}, "Expiration": {"Days": 365}},
    {"ID": "unfinished-uploads", "Status": "Enabled", "Filter": {"Prefix": ""}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 2}}]})
ORIGINS = sys.argv[1:]
s3.put_bucket_cors(Bucket=NAME, CORSConfiguration={"CORSRules": [{"AllowedMethods": ["PUT"], "AllowedOrigins": ORIGINS, "MaxAgeSeconds": 300,
    "AllowedHeaders": ["Content-Type", "If-None-Match", "x-amz-server-side-encryption", "x-amz-storage-class"]}]})
s3.put_object(Bucket=NAME, Key=FOLDER, ServerSideEncryption="AES256")  # The folder, visible in the AWS console.
print("FOLDER READY, all public access blocked:", all(s3.get_public_access_block(Bucket=NAME)["PublicAccessBlockConfiguration"].values()))

def call(method, url, body=None, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, method=method, headers=headers or {}), timeout=30) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, b"", dict(e.headers)

# The same address the website makes (services/live_class_recordings.py).
key, video = FOLDER + "probe/probe.mp4", b"0" * 200_000
params = {"Bucket": NAME, "Key": key, "ContentType": "video/mp4", "ContentLength": len(video), "ServerSideEncryption": "AES256", "StorageClass": "STANDARD_IA", "IfNoneMatch": "*"}
headers = {"Content-Type": "video/mp4", "x-amz-server-side-encryption": "AES256", "x-amz-storage-class": "STANDARD_IA", "If-None-Match": "*"}
put = s3.generate_presigned_url("put_object", Params=params, ExpiresIn=300)
try:
    pre = call("OPTIONS", put, headers={"Origin": ORIGINS[0], "Access-Control-Request-Method": "PUT", "Access-Control-Request-Headers": ",".join(h.lower() for h in headers)})
    other = call("OPTIONS", put, headers={"Origin": "https://example.com", "Access-Control-Request-Method": "PUT"})
    results = {
        "browser from the website may upload": pre[0] == 200,
        "browser from another site may not": other[0] == 403,
        "wrong size refused": call("PUT", put, video + b"1", headers)[0] == 403,
        "unencrypted refused": call("PUT", put, video, {k: v for k, v in headers.items() if "encryption" not in k})[0] == 403,
        "right file accepted": call("PUT", put, video, headers)[0] == 200,
        "same address cannot overwrite": call("PUT", put, video, headers)[0] == 412,
        "size confirmed": s3.head_object(Bucket=NAME, Key=key)["ContentLength"] == len(video),
        "public cannot watch": call("GET", put.split("?")[0])[0] == 403,
    }
    watch = s3.generate_presigned_url("get_object", Params={"Bucket": NAME, "Key": key}, ExpiresIn=60)
    part = call("GET", watch, headers={"Range": "bytes=100-199"})
    results["private link plays and can skip ahead"] = part[0] == 206 and len(part[1]) == 100 and part[2].get("Content-Type") == "video/mp4"
finally:
    s3.delete_object(Bucket=NAME, Key=key)
for name, ok in results.items():
    print("PASS" if ok else "FAIL", name)
assert all(results.values())
