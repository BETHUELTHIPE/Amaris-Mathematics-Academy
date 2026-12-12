"""Disposable QA identities, with encrypted replies from the staging hosts."""

import base64
import json
import re
import shlex
import subprocess
import time


ENC = r'''
def secret_reply(value):
    import base64, json
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    public=serialization.load_pem_public_key(base64.b64decode(PUBLIC))
    encrypted=public.encrypt(json.dumps(value).encode(), padding.OAEP(
        mgf=padding.MGF1(algorithm=hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    print("PRIVATE_FIXTURE_CIPHER:"+base64.b64encode(encrypted).decode(),flush=True)
'''


def remote_python(ssm,host,container,source, seconds=65):
    assert re.fullmatch(r"i-[0-9a-f]+",host) and re.fullmatch(r"[0-9a-f]{64}",container)
    b=base64.b64encode(source.encode()).decode()
    cmd="docker exec -w /app "+container+" python -u -c "+shlex.quote(f"import base64;exec(compile(base64.b64decode('{b}'),'<qa-fixture>','exec'))")
    response=ssm.send_command(InstanceIds=[host],DocumentName="AWS-RunShellScript",TimeoutSeconds=seconds,
        Parameters={"commands":[cmd],"executionTimeout":[str(seconds-5)]},Comment="Disposable private monitoring acceptance identity")
    cid=response["Command"]["CommandId"]
    for _ in range(seconds//2+10):
        try:r=ssm.get_command_invocation(CommandId=cid,InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:time.sleep(2);continue
        if r["Status"] in ("Pending","InProgress","Delayed"):time.sleep(2);continue
        if r["Status"]!="Success":
            # Do not echo remote output. Known exception class names suffice.
            tail=r.get("StandardErrorContent","")
            safe=[s for s in ("OperationalError","ImproperlyConfigured","AssertionError","ModuleNotFoundError","PermissionError","RuntimeError") if s in tail]
            relevant=[line for line in r.get("StandardOutputContent","").splitlines()
                      if re.fullmatch(r"AIRFLOW_FIXTURE_CLI_SAFE_CODE [A-Za-z0-9_ ,:-]{1,140}",line)]
            print("STAGING_FIXTURE_SAFE_FAILURE_CATEGORY",r["Status"],safe,relevant,flush=True)
            raise RuntimeError("Staging fixture command did not complete")
        return r["StandardOutputContent"].splitlines()
    raise TimeoutError("Staging fixture command did not finish")


def unpack(lines, key):
    item,=[v.split(":",1)[1] for v in lines if v.startswith("PRIVATE_FIXTURE_CIPHER:")]
    ciphertext=base64.b64decode(item,validate=True)
    assert len(ciphertext)==256
    text=subprocess.check_output(["openssl","pkeyutl","-decrypt","-inkey",str(key),"-pkeyopt","rsa_padding_mode:oaep",
                         "-pkeyopt","rsa_oaep_md:sha256","-pkeyopt","rsa_mgf1_md:sha256"],input=ciphertext,stderr=subprocess.DEVNULL)
    return json.loads(text)


DJANGO = r'''
import os
from pathlib import Path
for piece in Path("/proc/1/environ").read_bytes().split(b"\x00"):
    if b"=" in piece:
        k,v=piece.split(b"=",1)
        os.environ[k.decode()]=v.decode()
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
import django
django.setup()
from django.contrib.auth import get_user_model
from django.db import transaction
User=get_user_model()
'''


def django_users(ssm,host,rid,names,public,key):
    assert all(re.fullmatch(r"qa_mon_[a-f0-9]{14}_(?:admin|staff)",v) for v in names.values()) and names.keys()=={"admin","staff"}
    source=DJANGO+f"\nNAMES={names!r}\nPUBLIC={public!r}\n"+ENC+r'''
import secrets
passwords={role:secrets.token_urlsafe(26) for role in NAMES}
with transaction.atomic():
    assert not User.objects.filter(username__in=tuple(NAMES.values())).exists()
    for role,name in NAMES.items():
        User.objects.create_user(username=name,password=passwords[role],email="",is_staff=True,is_superuser=(role=="admin"),is_active=True)
secret_reply(passwords)
'''
    return unpack(remote_python(ssm,host,rid,source),key)


def delete_django(ssm,host,rid,names):
    assert all(re.fullmatch(r"qa_mon_[a-f0-9]{14}_(?:admin|staff)",v) for v in names.values())
    source=DJANGO+f"\nNAMES={names!r}\n"+r'''
with transaction.atomic():
    User.objects.filter(username__in=tuple(NAMES.values()),email="").delete()
assert not User.objects.filter(username__in=tuple(NAMES.values())).exists()
print("DJANGO_ACCEPTANCE_IDENTITIES_CLEARED")
'''
    assert "DJANGO_ACCEPTANCE_IDENTITIES_CLEARED" in remote_python(ssm,host,rid,source)


def airflow_user(ssm,host,rid,name,public,key):
    assert re.fullmatch(r"qa-stg-monitor-[a-f0-9]{14}",name)
    source=f"NAME={name!r}\nPUBLIC={public!r}\n"+ENC+r'''
import secrets, subprocess
password=secrets.token_urlsafe(32)
argv=["python","/app/ops/shared_airflow/ecs_task.py","cli","users","create","--username",NAME,
       "--firstname","Stage","--lastname","Canary","--role","Viewer","--email",NAME+"@example.invalid","--password",password]
result=subprocess.run(argv,capture_output=True,timeout=35)
if result.returncode:
    stage=(result.stdout+result.stderr).decode(errors="replace").lower()
    flags=("valueerror","permissionerror","startup_failed","members","duplicate","invalid","timeout","denied","traceback","not found","killed","no such","connection","does not exist","failed to add","failed to create","error creating","no user","user already","role viewer")
    print("AIRFLOW_FIXTURE_CLI_SAFE_CODE "+str(result.returncode)+" "+",".join(f.replace(" ","_") for f in flags if f in stage),flush=True)
    raise RuntimeError("Viewer fixture creation did not complete")
secret_reply({"password":password})
'''
    return unpack(remote_python(ssm,host,rid,source),key)["password"]


def delete_airflow(ssm,host,rid,name):
    assert re.fullmatch(r"qa-stg-monitor-[a-f0-9]{14}",name)
    source=f"NAME={name!r}\n"+r'''
import subprocess,sys
sys.path.insert(0,"/app/ops/shared_airflow")
from ecs_task import read_secrets,verify_metadata_role
import psycopg
cfg=read_secrets()
verify_metadata_role(cfg)
def present():
    with psycopg.connect(cfg["SHARED_AIRFLOW_DATABASE_URL"],connect_timeout=5) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SELECT count(*) FROM amaris_airflow.ab_user WHERE username=%s",(NAME,))
            count,=cursor.fetchone()
            assert count in (0,1)
            return count==1
if present():
    argv=["python","/app/ops/shared_airflow/ecs_task.py","cli","users","delete","--username",NAME]
    result=subprocess.run(argv,capture_output=True,timeout=42)
    if result.returncode:
        stage=(result.stdout+result.stderr).decode(errors="replace").lower()
        flags=("valueerror","permissionerror","startup_failed","members","duplicate","invalid","timeout","denied","traceback","not found","killed","no such","connection","does not exist","failed to delete")
        print("AIRFLOW_FIXTURE_CLI_SAFE_CODE "+str(result.returncode)+" "+",".join(f.replace(" ","_") for f in flags if f in stage),flush=True)
assert not present(),"Exact synthetic Airflow Viewer is still present"
print("AIRFLOW_ACCEPTANCE_IDENTITY_CLEARED")
'''
    assert "AIRFLOW_ACCEPTANCE_IDENTITY_CLEARED" in remote_python(ssm,host,rid,source)
