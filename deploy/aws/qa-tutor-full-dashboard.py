"""Actual signed-in browser acceptance using an approved staging tutor or disposable staging-only account."""
import io
import json
import os
import re
import secrets
import urllib.request
import urllib.error
import uuid
from urllib.parse import urlsplit
import boto3
import psycopg
from dotenv import dotenv_values
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

PROJECT="atyhhjwwxgzeurnwayay"
ORIGIN="https://16.171.164.5"
BASE=f"https://{PROJECT}.supabase.co/auth/v1/admin/users"
SHA="89ae4dd9a0d934b04da37b6afcc26572daedb41e"
ACCOUNT="110156539003"
BACK_DIGEST="sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1"
FRONT_DIGEST="sha256:9c168fd1861c84dcce5634d1f905b3fd0051f1227d8350d81119a5900bbad488"
PREVIOUS_SHA="6005d136521293c77ae1eb8e99bd822ad9e3ebee"

def annotate(level, message):
    """Print a plain line and a GitHub annotation. Annotations survive when job logs are unreadable.
    Only stage names, HTTP status codes and our own assertion text are ever passed in: never credentials."""
    print(message, flush=True)
    print(f"::{level} title=Tutor dashboard gate::{message}", flush=True)


def request(url, headers=None, method="GET", data=None):
    req=urllib.request.Request(url,headers={"Accept":"application/json",**(headers or {}),**({"Content-Type":"application/json"} if data is not None else {})},method=method,data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req,timeout=20) as reply:
        raw=reply.read()
        return json.loads(raw) if raw else None

def runtime():
    s=boto3.Session(region_name="eu-north-1")
    assert s.client("sts").get_caller_identity()["Account"]==ACCOUNT
    ecs=s.client("ecs")
    svc=ecs.describe_services(cluster="amaris-ecs-staging",services=["amaris-web-staging-stateless"])["services"][0]
    assert svc["runningCount"]==2 and not svc["pendingCount"]
    cluster="amaris-ecs-staging"
    arns=ecs.list_tasks(cluster=cluster, serviceName=svc["serviceName"], desiredStatus="RUNNING")["taskArns"]
    tasks=ecs.describe_tasks(cluster=cluster,tasks=arns)["tasks"]
    expected={"backend":BACK_DIGEST,"frontend":FRONT_DIGEST}
    assert len(tasks)==2 and all(t["healthStatus"]=="HEALTHY" and t["taskDefinitionArn"]==svc["taskDefinition"] and expected.items() <= {c["name"]:c.get("imageDigest") for c in t["containers"]}.items() for t in tasks), "Live ECS replicas do not match the tested backend and frontend."
    task=ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
    backend,=[c for c in task["containerDefinitions"] if c["name"]=="backend"]
    ref,=[x["valueFrom"] for x in backend["secrets"] if x["name"]=="AMARIS_RUNTIME_ENV"]
    if ref.startswith(f"arn:aws:ssm:eu-north-1:{ACCOUNT}:parameter/") or ref.startswith("/amaris/aws-staging/"):
        raw=s.client("ssm").get_parameter(Name=ref,WithDecryption=True)["Parameter"]["Value"]
    elif ref.startswith(f"arn:aws:secretsmanager:eu-north-1:{ACCOUNT}:secret:"):
        raw=s.client("secretsmanager").get_secret_value(SecretId=ref)["SecretString"]
    else:
        raise RuntimeError("Unsupported secret reference")
    config=dotenv_values(stream=io.StringIO(raw),interpolate=False)
    assert config.get("SUPABASE_PROJECT_REF")==PROJECT
    url=urlsplit(config["DATABASE_URL"])
    assert url.hostname==f"db.{PROJECT}.supabase.co" or (url.hostname.endswith(".pooler.supabase.com") and url.username.endswith("."+PROJECT))
    return config

def main():
    try:
        deployed=str(request(ORIGIN+"/health/version/").get("git_sha"))
    except Exception as exc:
        annotate("error",f"BLOCK: staging origin /health/version/ unreachable ({type(exc).__name__}).")
        raise SystemExit(1) from None
    if deployed not in {SHA,PREVIOUS_SHA}:
        annotate("error",f"BLOCK: deployed git_sha {deployed[:12]} differs from the pinned {SHA[:12]}; deploy the pinned release or update SHA.")
        raise SystemExit(1)
    if deployed==PREVIOUS_SHA:
        print("NOTICE: staging version endpoint reports the previous SHA; acceptance will pin both actual ECS digests and verify the changed API and browser behavior.",flush=True)
    email=os.getenv("STAGING_TEST_TUTOR_EMAIL","").strip()
    password=os.getenv("STAGING_TEST_TUTOR_PASSWORD","")
    auth_id=None
    django_id=None
    db=None
    headers=None
    stage="temporary-identity"
    missing_route_checks=[]
    try:
        if not email or not password:
            config=runtime()
            key=config.get("SUPABASE_SERVICE_ROLE_KEY") or config.get("SUPABASE_SECRET_KEY")
            if not key and os.getenv("SUPABASE_AUTH_MANAGEMENT_TOKEN"):
                keys=request(f"https://api.supabase.com/v1/projects/{PROJECT}/api-keys",{"Authorization":"Bearer "+os.environ["SUPABASE_AUTH_MANAGEMENT_TOKEN"]})
                key=next((k.get("api_key") for k in keys if k.get("name")=="service_role"),None)
            assert key,"Missing staging test credentials or staging admin API key"
            headers={"apikey":key,"Authorization":"Bearer "+key}
            tag=uuid.uuid4().hex
            email="qa-tutor-"+tag+"@example.test"
            password=secrets.token_urlsafe(36)
            user=request(BASE,headers,"POST",{"email":email,"password":password,"email_confirm":True})
            auth_id=user["id"]
            db=psycopg.connect(config["DATABASE_URL"],sslmode="require",autocommit=True,connect_timeout=10)
            with db.transaction():
                row=db.execute("INSERT INTO auth_user (password, is_superuser, username, first_name, last_name, email, is_staff, is_active, date_joined) VALUES (%s,false,%s,'QA','Tutor',%s,false,true,now()) RETURNING id",("!", "qa-tutor-"+tag,email)).fetchone()
                django_id=row[0]
                group,=db.execute("SELECT id FROM auth_group WHERE name='Tutors'").fetchone()
                db.execute("INSERT INTO auth_user_groups(user_id,group_id) VALUES (%s,%s)",(django_id,group))
        stage="direct-auth-and-tutor-api"
        config=runtime()
        pub=config.get("SUPABASE_PUBLISHABLE_KEY") or config.get("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY") or config.get("SUPABASE_ANON_KEY")
        if pub:
            try:
                auth=request(f"https://{PROJECT}.supabase.co/auth/v1/token?grant_type=password",{"apikey":pub},"POST",{"email":email,"password":password})
                assert auth["user"].get("email_confirmed_at") and auth.get("access_token")
                print("PASS: staging Supabase password authentication and verified email.",flush=True)
                token=auth["access_token"]
                dashboard=request(ORIGIN+"/api/v1/tutor/dashboard/",{"Authorization":"Bearer "+token})
                assert "tutor" in dashboard
                print("PASS: genuine approved tutor authenticated against deployed private Django API.",flush=True)
                routes={"dashboard":"dashboard","earnings":"earnings","videos":"videos","personnel":"personnel","library":"library"}
                for label,suffix in routes.items():
                    path=ORIGIN+"/api/v1/tutor/"+suffix+"/"
                    try:
                        denied=None
                        try:
                            request(path)
                        except urllib.error.HTTPError as exc:
                            denied=exc.code
                        assert denied in (401,403), f"expected anonymous denial; got {denied}"
                        data=request(path,{"Authorization":"Bearer "+token})
                        assert isinstance(data,(dict,list)), "private route did not return JSON records"
                        if label == "earnings":
                            assert isinstance(data.get("payment_history"), dict), "Payout history payload is missing"
                        print(f"PASS: tutor {label}: anonymous denied; authenticated JSON returned.",flush=True)
                    except (AssertionError, urllib.error.HTTPError) as exc:
                        code=exc.code if isinstance(exc,urllib.error.HTTPError) else str(exc)
                        missing_route_checks.append(label)
                        annotate("error",f"Tutor {label} private read not verified ({code})")
            except urllib.error.HTTPError as exc:
                annotate("error",f"BLOCK: direct authentication/API HTTP {exc.code}")
                raise
        else:
            print("Protected staging publishable key unavailable for direct preflight; testing browser only.",flush=True)
        stage="browser-launch"
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,env={key:os.environ[key] for key in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if key in os.environ})
            ctx=browser.new_context(viewport={"width":390,"height":844},timezone_id="Africa/Johannesburg",locale="en-ZA",reduced_motion="reduce")
            page=ctx.new_page()
            def observe_response(response):
                url=urlsplit(response.url)
                if url.hostname=="16.171.164.5" and response.request.method=="POST" and url.path.startswith("/tutor/"):
                    print("Tutor browser POST response status:",response.status,flush=True)
            def observe_console(message):
                if message.type=="error":
                    value=message.text.lower()
                    markers=("server action","hydration","chunkloaderror","cors","failed to fetch","content security policy","invalid origin")
                    for marker in markers:
                        if marker in value:
                            print("Browser diagnostic category:",marker,flush=True)
            page.on("response",observe_response)
            page.on("console",observe_console)
            page.on("pageerror",lambda _: print("Browser JavaScript exception observed.",flush=True))
            page.set_default_timeout(30000)
            stage="anonymous-dashboard-guard"
            def log_surface(label, response):
                parsed=urlsplit(page.url)
                same_origin=parsed.scheme=="https" and parsed.netloc==urlsplit(ORIGIN).netloc
                known_path=parsed.path if parsed.path in ("/","/login","/tutor/login","/tutor/dashboard","/tutor/verify-email","/not-found") else "other"
                status=response.status if response else "none"
                print(f"{label}: HTTP {status}; same origin={same_origin}; path={known_path}; login control visible={page.locator('input[name=email]').count()>0}",flush=True)
                return same_origin,known_path,status
            res=page.goto(ORIGIN+"/tutor/dashboard",wait_until="domcontentloaded")
            log_surface("Anonymous tutor dashboard initial response",res)
            try:
                page.wait_for_url(re.compile(r"^https://16\.171\.164\.5/(?:tutor/)?login(?:\?|$)"),timeout=14000,wait_until="domcontentloaded")
            except PlaywrightTimeoutError:
                pass
            own,kind,_=log_surface("Anonymous tutor dashboard after navigation",None)
            if own and kind=="/login":
                next_path=page.evaluate("() => new URL(location.href).searchParams.get('next')")
                print("Generic login preserves tutor dashboard target:",next_path=="/tutor/dashboard",flush=True)
            anon_pass=own and kind=="/tutor/login"
            if not anon_pass:
                annotate("error","Anonymous tutor browser route did not show the expected tutor login; API denial was checked separately.")
            else:
                print("PASS: anonymous tutor dashboard redirects to tutor login.",flush=True)
            page.close()
            page=ctx.new_page()
            page.on("response",observe_response)
            page.on("console",observe_console)
            page.on("pageerror",lambda _: print("Browser JavaScript exception observed.",flush=True))
            page.set_default_timeout(30000)
            stage="tutor-login-form"
            res=page.goto(ORIGIN+"/tutor/login",wait_until="domcontentloaded")
            own,kind,status=log_surface("Tutor sign-in page",res)
            assert own and kind=="/tutor/login" and status==200, "Tutor login route did not return successful same-origin HTML."
            page.locator('input[name="email"]').fill(email)
            page.locator('input[name="password"]').fill(password)
            stage="tutor-login-submission"
            page.get_by_role("button",name="Sign in to tutor dashboard").click()
            print("Tutor form submitted; waiting for authenticated redirect.",flush=True)
            page.wait_for_function("() => location.pathname === '/tutor/dashboard' || location.pathname === '/tutor/verify-email' || (location.pathname === '/tutor/login' && location.search.includes('error='))",timeout=45000)
            loc=urlsplit(page.url)
            if loc.path!="/tutor/dashboard":
                outcome="email-not-verified" if loc.path=="/tutor/verify-email" else "invalid-credentials" if "error=credentials" in loc.query else "auth-unavailable"
                annotate("error",f"BLOCK: tutor login result: {outcome}")
                raise RuntimeError("Tutor login rejected")
            stage="tutor-approved-dashboard"
            page.get_by_role("heading",name="Your teaching slots").wait_for()
            page.get_by_role("heading",name="Offer a new live Zoom class").wait_for()
            print("PASS: genuine Supabase-verified approved tutor browser sign-in.",flush=True)
            stage="full-tutor-route-audit"
            from qa_tutor_surfaces import audit
            audit(browser,ctx,ORIGIN,page)
            stage="responsive-tabs"
            for width in (320,390,768,1024,1440,1920):
                page.set_viewport_size({"width":width,"height":900})
                for label,heading in (("Teaching","Teaching activity"),("Performance","Student performance"),("Earnings","Payments & service activity")):
                    tab=page.get_by_role("button",name=label,exact=True)
                    heading_locator=page.get_by_role("heading",name=heading,exact=True)
                    for attempt in range(3):
                        tab.focus()
                        page.keyboard.press("Enter")
                        try:
                            heading_locator.wait_for(timeout=4000)
                            assert tab.get_attribute("aria-pressed")=="true"
                            break
                        except (PlaywrightTimeoutError, AssertionError):
                            if attempt == 2:
                                raise AssertionError(f"{label} keyboard activation did not settle at {width}px") from None
                            print(f"TUTOR_INTERACTION {label} at {width}px needed a repeat activation.",flush=True)
                    if label == "Earnings":
                        page.get_by_role("heading",name="Confirmed bank payments",exact=True).wait_for()
                    page.wait_for_timeout(200)
                    dims=page.evaluate("() => ({width:innerWidth,scroll:Math.max(document.documentElement.scrollWidth,document.body.scrollWidth)})")
                    assert dims["scroll"]<=dims["width"]+2, f"Overflow at {width}px in {label}"
                print(f"PASS: all three tutor dashboard sections at {width}px; keyboard navigation.",flush=True)
            stage="session-persistence"
            page.reload(wait_until="domcontentloaded")
            page.get_by_role("heading",name="Your teaching slots").wait_for()
            print("PASS: tutor session persists after reload.",flush=True)
            annotate("notice","PASS: every tutor dashboard browser stage completed (login, responsive sections 320-1920px, session persistence).")
            stage="private-api-coverage-and-version-recheck"
            assert anon_pass, "Anonymous browser redirect did not pass."
            assert not missing_route_checks, "One or more private API reads did not pass."
            assert pub, "Staging publishable key missing; private API reads did not run."
            assert request(ORIGIN+"/health/version/").get("git_sha")==deployed, "Staging release label changed during browser QA."
            runtime()
            ctx.close()
            browser.close()
    except Exception as exc:
        # Our own assertions/errors carry safe, developer-written text (for example "Overflow at 320px in Earnings").
        # Playwright and database errors are never echoed: their call logs can contain typed credentials.
        detail=f": {str(exc)[:160]}" if type(exc) in (AssertionError,RuntimeError) and str(exc) else ""
        annotate("error",f"BLOCK: {stage} failed ({type(exc).__name__}){detail}. No credentials or personal records logged.")
        raise SystemExit(1) from None
    finally:
        if db:
            if django_id:
                with db.transaction():
                    db.execute("DELETE FROM auth_user_groups WHERE user_id=%s",(django_id,))
                    db.execute("DELETE FROM auth_user WHERE id=%s AND email=%s",(django_id,email))
            db.close()
        if auth_id and headers:
            request(BASE+"/"+auth_id,headers,"DELETE")
            print("PASS: disposable staging Auth and Django identity removed.",flush=True)

if __name__=="__main__":
    main()
