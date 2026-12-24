"""TEMPORARY: remove the release check's own small file from the class recordings folder; list anything else."""
import re, boto3
s3, B, CHECK = boto3.client("s3", region_name="eu-north-1"), "amaris-staging-class-recordings-110156539003", "live-class-recordings/release-check/check.txt"
rows = {x["Key"]: x["Size"] for x in s3.list_objects_v2(Bucket=B, Prefix="live-class-recordings/")["Contents"]}
if rows.get(CHECK) == 5 and s3.get_object(Bucket=B, Key=CHECK)["Body"].read() == b"check":
    s3.delete_object(Bucket=B, Key=CHECK)
    print("LEFTOVER check file removed")
others = [k for k in rows if k not in (CHECK, "live-class-recordings/")]
print("LEFTOVER other files", len(others), [re.sub(r"[^/]+$", "FILE", k)[:40] for k in others[:3]])
