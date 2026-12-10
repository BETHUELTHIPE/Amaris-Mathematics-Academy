import json, os, pathlib, re, subprocess, time
from playwright.sync_api import sync_playwright
from request_correlation_proxy import patch_command

d=pathlib.Path(os.environ["RUNNER_TEMP"])
config=r"""cat >/etc/nginx/conf.d/default.conf <<'CONF'
server {
    listen 8080 default_server;
    access_log off;
    location = /__alb/ready {
        proxy_pass http://127.0.0.1:9080/health/ready/;
        proxy_set_header Host 127.0.0.1;
        proxy_set_header X-Forwarded-Proto https;
    }
    location ~ ^/(api/v1/|admin/|health/) {
        include /etc/nginx/conf.d/backend.inc;
    }
    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_set_header Host 127.0.0.1;
        proxy_set_header X-Forwarded-Proto https;
    }
}
CONF
cat >/etc/nginx/conf.d/backend.inc <<'INC'
proxy_pass http://127.0.0.1:9080;
proxy_set_header Host 127.0.0.1;
proxy_set_header X-Forwarded-Proto https;
INC
"""
patched=patch_command(["/bin/sh","-ec",config],"127.0.0.1")[2]
for tag,path in [("CONF","default.conf"),("INC","backend.inc")]:
    parts=patched.split("<<'"+tag+"'\n",1)[1].split("\n"+tag+"\n",1)
    (d/path).write_text(parts[0]+"\n")
assert "/dev/stdout" in patched and "$request_uri" not in patched
ng=subprocess.Popen(["docker","run","--rm","--network","host","--name","amaris-request-proxy",
    "-v",f"{d/'default.conf'}:/etc/nginx/conf.d/default.conf:ro","-v",f"{d/'backend.inc'}:/etc/nginx/conf.d/backend.inc:ro",
    "nginx:1.28-alpine"],stdout=open(d/"nginx-correlation.log","w"),stderr=subprocess.STDOUT)
base="http://127.0.0.1:8080"
import urllib.request
try:
    for _ in range(45):
        try:
            urllib.request.urlopen(base+"/api/v1/courses/",timeout=2).close()
            break
        except OSError:
            time.sleep(.5)
    else: raise RuntimeError("proxy did not start")
    forged="AMR-"+"9"*32
    with sync_playwright() as p:
        b=p.chromium.launch()
        ctx=b.new_context(extra_http_headers={"x-correlation-id":forged,"x-amaris-correlation-id":forged})
        page=ctx.new_page()
        page.route("**/*",lambda route: route.continue_() if route.request.url.startswith(base+"/") and route.request.method in ("GET","HEAD") else route.abort())
        response=page.goto(base+"/courses/university-calculus-foundations",wait_until="domcontentloaded")
        assert response and response.status==200
        page.get_by_role("heading",name="Request correlation fixture",exact=True).wait_for(timeout=10000)
        rid=response.headers.get("x-correlation-id","")
        assert rid!=forged and re.fullmatch(r"AMR-[a-f0-9]{32}",rid),rid
        first=ctx.request.get(base+"/api/v1/courses/")
        second=ctx.request.get(base+"/api/v1/courses/")
        denied=ctx.request.get(base+"/api/v1/student/orders/")
        assert first.status==second.status==200 and denied.status in (401,403)
        assert "no-store" in denied.headers.get("cache-control","")
        ids=[rid]+[v.headers.get("x-correlation-id") for v in (first,second,denied)]
        assert len(set(ids))==4 and all(x and x!=forged for x in ids)
        b.close()
    files={"nginx":d/"nginx-correlation.log","frontend":d/"frontend-correlation.log","django":d/"django-correlation.log"}
    for _ in range(24):
        records={}
        for name,f in files.items():
            rows=[]
            for line in f.read_text(errors="replace").splitlines():
                try: v=json.loads(line[line.index('{'):])
                except (ValueError,TypeError):continue
                if v.get("request_id") in ids and v.get("component")==name:rows.append(v)
            records[name]=rows
        if all(any(e["request_id"]==rid for e in rows) for rows in records.values()):break
        time.sleep(.25)
    else:raise AssertionError({k:[e.get("request_id") for e in v] for k,v in records.items()})
    assert all(any(e["request_id"]==x for e in records["django"]) for x in ids)
    assert all(e.get("request_id")!=forged for rows in records.values() for e in rows)
    print("CORRELATION_E2E",json.dumps({"same_request_id":rid,"components":list(records),
        "fresh_ids_on_repeated_api":True,"anonymous_private_denied":True,"public_spoof_rejected":True}),flush=True)
    (d/"request-correlation-evidence.json").write_text(json.dumps(records,indent=2))
finally:
    subprocess.run(["docker","rm","-f","amaris-request-proxy"],check=False)
    ng.wait(timeout=15)
