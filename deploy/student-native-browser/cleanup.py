"""Destroy just the random fixture object if the native candidate created it."""
import hashlib,json,os,re,subprocess
from pathlib import Path
root=Path(os.environ["RUNNER_TEMP"])
manifest=root/"student-video-synthetic.json"
if not manifest.exists():
    print("No storage transaction attempted.")
    raise SystemExit(0)
m=json.loads(manifest.read_text())
t=json.loads((root/"student-video-target.json").read_text())
assert m["bucket"]==t["bucket"] and re.fullmatch(r"video-request-documents/00000000-0000-4000-8000-000000009316/video-requests/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/documents/[0-9a-f]{16}-[0-9a-f]{12}\.pdf",m["key"])
def aws(*args):
    p=subprocess.run(["aws","s3api",*args,"--bucket",m["bucket"],"--expected-bucket-owner","110156539003","--region","eu-north-1","--output","json"],capture_output=True,text=True,timeout=20)
    assert p.returncode==0,"Fixture cleanup command did not succeed"
    return json.loads(p.stdout) if p.stdout.strip() else {}
result=aws("list-object-versions","--prefix",m["key"])
assert not result.get("IsTruncated")
versions=[item for item in result.get("Versions",[]) if item["Key"]==m["key"]]
markers=[item for item in result.get("DeleteMarkers",[]) if item["Key"]==m["key"]]
assert not markers and len(versions)<=1
for v in versions:
    file=root/"student-video-cleanup-readback.pdf"
    aws("get-object","--key",m["key"],"--version-id",v["VersionId"],str(file))
    assert hashlib.sha256(file.read_bytes()).digest()==hashlib.sha256(b"%PDF-1.4\nSynthetic Amaris student video attachment\n%%EOF\n").digest()
    file.unlink()
    aws("delete-object","--key",m["key"],"--version-id",v["VersionId"])
remaining=aws("list-object-versions","--prefix",m["key"])
assert not any(v["Key"]==m["key"] for v in remaining.get("Versions",[])+remaining.get("DeleteMarkers",[]))
print("No synthetic student video attachment object version remains.")
