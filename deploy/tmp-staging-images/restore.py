"""TEMPORARY: copy one deleted image back to the registry from the server that is running it, over a private AWS session."""
import base64, json, os, re, secrets, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path
import boto3
R, C, REPO = "eu-north-1", "amaris-ecs-staging", "amaris-staging-frontend"
service, name, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
ecs, ecr, ssm, sts = (boto3.client(n, region_name=R) for n in ("ecs", "ecr", "ssm", "sts"))
say = lambda *a: print("IMG", *a, flush=True)
registry = f'{sts.get_caller_identity()["Account"]}.dkr.ecr.{R}.amazonaws.com'
svc = ecs.describe_services(cluster=C, services=[service])["services"][0]
want = next(c["image"] for c in ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]["containerDefinitions"] if c["name"] == name).split("@")[1]
if ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageDigest": want}])["images"]: say(name, "already in the registry"); sys.exit()
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=service, desiredStatus="RUNNING")["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == name)
assert re.fullmatch(r"[a-f0-9]{64}", box["runtimeId"])
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
key = secrets.token_urlsafe(32)
packed = base64.b64encode(Path(__file__).with_name("restore_host.py").read_bytes()).decode()
cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", TimeoutSeconds=570, Parameters={"commands": [f"printf '%s' {packed} | base64 -d | python3 - {box['runtimeId']} {port} {key}"], "executionTimeout": ["1500"]})["Command"]["CommandId"]
tunnel = subprocess.Popen(["aws", "ssm", "start-session", "--region", R, "--target", host, "--document-name", "AWS-StartPortForwardingSession", "--parameters", json.dumps({"portNumber": [str(port)], "localPortNumber": [str(port)]})], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    url, image = f"http://127.0.0.1:{port}/{key}", None
    for _ in range(50):
        assert tunnel.poll() is None, "the private session ended"
        try: image = urllib.request.urlopen(url + "/ready", timeout=2).read(100).decode(); break
        except (urllib.error.URLError, OSError): time.sleep(1)
    assert image and re.fullmatch(r"sha256:[a-f0-9]{64}", image), "the server did not offer the image"
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "image.tar.gz"
        subprocess.run(["curl", "-sSf", "--max-time", "1380", "-o", str(f), url + "/image"], check=True)
        say(name, "copied", round(f.stat().st_size / 1e6), "MB")
        subprocess.run(["docker", "load", "--input", str(f)], stdout=subprocess.DEVNULL, check=True)
finally:
    tunnel.terminate()
    try: ssm.cancel_command(CommandId=cid, InstanceIds=[host])
    except Exception as x: say("cancel", type(x).__name__)
got = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}} {{.Architecture}}", image], text=True).strip()
assert got == image + " arm64", got
tag = f"inuse-{name}-{want[7:19]}"
subprocess.run(["docker", "tag", image, f"{registry}/{REPO}:{tag}"], check=True)
subprocess.run(["docker", "push", "-q", f"{registry}/{REPO}:{tag}"], check=True, stdout=subprocess.DEVNULL)
res = ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageTag": tag}])["images"][0]
assert json.loads(res["imageManifest"])["config"]["digest"] == image, "the stored image differs from the running one"
say(name, "RESTORED as", tag, res["imageId"]["imageDigest"], "same address as before" if res["imageId"]["imageDigest"] == want else "new address, same contents")
