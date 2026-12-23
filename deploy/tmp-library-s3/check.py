"""TEMPORARY, read-only: is the worksheet uploaded through the website in the private library bucket, unchanged?"""
import hashlib, urllib.request, urllib.error
import boto3
B = "amaris-staging-tutor-library-110156539003"
WANT = "9f306d8986b15fd993ee7e9a0ba0ab36106b5b6c356a675564a48cede418a945"
s3 = boto3.client("s3", region_name="eu-north-1")
rows = s3.list_objects_v2(Bucket=B).get("Contents", [])
print("CHECK files in bucket", len(rows))
for o in rows:
    r = s3.get_object(Bucket=B, Key=o["Key"]); body = r["Body"].read()
    try:
        public = urllib.request.urlopen(f"https://{B}.s3.eu-north-1.amazonaws.com/{o['Key']}", timeout=8).status
    except urllib.error.HTTPError as e:
        public = e.code
    print("CHECK folder", o["Key"].rsplit("/", 1)[0], "| size", len(body), "| same as original", hashlib.sha256(body).hexdigest() == WANT,
          "| encrypted", r.get("ServerSideEncryption"), "| has version", bool(r.get("VersionId")), "| saved", o["LastModified"].isoformat()[:19], "| without sign-in", public)
