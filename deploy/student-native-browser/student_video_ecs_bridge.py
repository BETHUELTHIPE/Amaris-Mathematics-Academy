"""Transport only: call the real AWS adapter with the existing ECS container role.

This test-only module is not deployed. SSM carries synthetic fixture bytes only.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit
from uuid import UUID

from django.core.files.storage import Storage
from amaris_cms.settings import *

assert os.environ["DATABASE_URL"].startswith("postgres://ci:ci@127.0.0.1:5432/amaris_student_video_e2e")
ROOT = Path(os.environ["RUNNER_TEMP"]).resolve()
MANIFEST = ROOT / "student-video-synthetic.json"
TARGET = json.loads((ROOT / "student-video-target.json").read_text())
FIXTURE = b"%PDF-1.4\nSynthetic Amaris student video attachment\n%%EOF\n"
AWS = ["aws", "--region", "eu-north-1", "--output", "json"]
SCRIPT = r"""
import base64, hashlib, json, os, re, sys
from botocore import UNSIGNED
from botocore.client import Config
import boto3
from django.conf import settings
from django.core.files.base import ContentFile
settings.configure()
from amaris_cms.storage import HomeworkPrimaryS3Storage
a=json.loads(base64.b64decode(sys.argv[1]))
env=dict(os.environ)
for line in env.get("AMARIS_RUNTIME_ENV","").splitlines():
    k,sep,v=line.partition("=")
    if sep: env.setdefault(k,v)
bucket=env["AMARIS_HOMEWORK_S3_BUCKET"]
assert re.fullmatch(r"amaris[a-z0-9.-]*stag(?:ing)?[a-z0-9.-]+",bucket)
assert re.fullmatch(r"video-request-documents/00000000-0000-4000-8000-000000009316/video-requests/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/documents/[0-9a-f]{16}-[0-9a-f]{12}\.pdf",a["key"])
assert a["sha"] == hashlib.sha256(b"%PDF-1.4\nSynthetic Amaris student video attachment\n%%EOF\n").hexdigest()
storage=HomeworkPrimaryS3Storage(bucket_name=bucket,region_name="eu-north-1",
    endpoint_url="https://s3.eu-north-1.amazonaws.com",addressing_style="virtual",
    default_acl=None,signature_version="s3v4",querystring_auth=True,
    querystring_expire=60,file_overwrite=True, object_parameters={"ServerSideEncryption": "AES256"})
session=storage._create_session()
assert session.get_credentials().method=="container-role"
role=session.client("sts",config=Config(retries={"max_attempts":0},connect_timeout=3,read_timeout=3)).get_caller_identity()["Arn"]
assert ":assumed-role/"+a["role"]+"/" in role
client=session.client("s3",config=Config(retries={"max_attempts":0},connect_timeout=3,read_timeout=3))
key=a["key"]
if a["operation"]=="save":
    assert storage.save(key,ContentFile(b"%PDF-1.4\nSynthetic Amaris student video attachment\n%%EOF\n"),max_length=500)==key
    saved=client.get_object(Bucket=bucket,Key=key)
    assert hashlib.sha256(saved["Body"].read()).hexdigest()==a["sha"]
    assert saved["ServerSideEncryption"] in ("AES256","aws:kms","aws:kms:dsse")
    unsigned=boto3.client("s3",region_name="eu-north-1",config=Config(signature_version=UNSIGNED,retries={"max_attempts":0},connect_timeout=3,read_timeout=3))
    from botocore.exceptions import ClientError
    try:
        unsigned.head_object(Bucket=bucket,Key=key)
    except ClientError as error:
        assert error.response["ResponseMetadata"]["HTTPStatusCode"] == 403, "Unexpected unsigned access result"
    else:
        raise RuntimeError("Unsigned read was allowed")
    print(json.dumps({"bucket":bucket,"key":key,"version":saved.get("VersionId"),"sha":a["sha"],"unsigned_denied":True}))
elif a["operation"]=="url":
    print(json.dumps({"url":storage.url(key,parameters=a["params"])}))
else:
    raise RuntimeError("invalid operation")
"""

def aws(*args):
    proc = subprocess.run([*AWS,*args], text=True, capture_output=True, timeout=23)
    if proc.returncode:
        raise OSError("AWS test control plane request failed")
    return json.loads(proc.stdout)

def remote(operation,key,params=None):
    if not re.fullmatch(r"video-request-documents/00000000-0000-4000-8000-000000009316/video-requests/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/documents/[0-9a-f]{16}-[0-9a-f]{12}\.pdf",key):
        raise OSError("Test may write only generated Student video attachment fixtures")
    request=base64.b64encode(json.dumps({"operation":operation,"key":key,
      "sha":hashlib.sha256(FIXTURE).hexdigest(),"role":TARGET["role"],"params":params or {}}).encode()).decode()
    if operation == "save":
        # Keep the intended key even if readback fails after a successful PUT.
        with MANIFEST.open("x") as handle:
            json.dump({"bucket":TARGET["bucket"],"key":key,"pending":True}, handle)
    command=f"docker exec -i {TARGET['container']} python - {request} <<'PYREMOTE'\n{SCRIPT}\nPYREMOTE"
    ident=aws("ssm","send-command","--instance-ids",TARGET["host"],"--document-name","AWS-RunShellScript",
              "--comment","Run-scoped Student video attachment native S3 synthetic fixture", "--timeout-seconds","35",
              "--parameters",json.dumps({"commands":[command],"executionTimeout":["22"]}))["Command"]["CommandId"]
    final=None
    for _ in range(18):
        time.sleep(1)
        try:
            final=aws("ssm","get-command-invocation","--command-id",ident,"--instance-id",TARGET["host"])
        except OSError:
            continue
        if final["Status"] not in ("Pending","InProgress","Delayed"):
            break
    if not final or final["Status"]!="Success":
        err=(final or {}).get("StandardErrorContent","")
        if "AccessDenied" in err:
            print("Student video attachment native ECS S3 operation denied:",operation,flush=True)
        else:
            print("Student video attachment isolated operation did not pass:",operation,flush=True)
        raise OSError("Private AWS fixture operation did not pass")
    return json.loads(final["StandardOutputContent"].strip())

class NativeViaEcs(Storage):
    querystring_auth=True

    def save(self,name,content,max_length=None):
        assert content.read(len(FIXTURE)+1)==FIXTURE
        result=remote("save",name)
        assert result["bucket"]==TARGET["bucket"] and result["key"]==name
        MANIFEST.write_text(json.dumps(result))
        return name

VIDEO_REQUEST_DOCUMENTS_AWS_ENABLED=True
STORAGES={**STORAGES,"video_request_documents_aws":{"BACKEND":"student_video_ecs_bridge.NativeViaEcs"}}
