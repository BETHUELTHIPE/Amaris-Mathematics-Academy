"""Loopback-only dependencies for QA; starts the unmodified Amaris Django application."""
from __future__ import annotations

import base64
import json
import math
import os
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import boto3
import jwt
import uvicorn
from botocore.config import Config
from moto.server import ThreadedMotoServer

AUTH = "http://127.0.0.1:3002"
S3 = "http://127.0.0.1:3004"
BUCKET = "classroom-fixture-only"
STATE = Path("/tmp/amaris-classroom-flow-reads.json")
PUBLISH = "fixture-public-key-no-real-service"
KEY = "loopback-fixture-jwt-signing-key-only-not-for-deployment"
OWNERS = [
    ("00000000-0000-4000-8000-000000000001", "Classroom", "Owner"),
    ("00000000-0000-4000-8000-000000000002", "Classroom", "Other"),
    ("00000000-0000-4000-8000-000000000003", "Classroom", "Unpaid"),
]

assert os.environ.get("AMARIS_E2E_LOCAL") == "1"
assert os.environ.get("SUPABASE_URL") == AUTH
assert os.environ.get("SUPABASE_PUBLISHABLE_KEY") == PUBLISH
assert os.environ.get("AMARIS_MATH_TUTOR_S3_BUCKET") == BUCKET
assert os.environ.get("AMARIS_MATH_TUTOR_API_KEY") == "no-provider-synthetic-fixture"
assert os.environ.get("DATABASE_URL", "").split("@")[-1] == "127.0.0.1:5432/amaris"
assert os.environ.get("DJANGO_CACHE_URL") == "redis://127.0.0.1:6379/0"
assert not any(os.environ.get(k) for k in ("OPENAI_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SESSION_TOKEN"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
now = int(time.time())
sessions = []
for uid, first, last in OWNERS:
    user = {"id": uid, "aud": "authenticated", "role": "authenticated",
            "email": f"{first.lower()}-{last.lower()}@example.test",
            "email_confirmed_at": "2026-01-01T00:00:00Z", "created_at": "2026-01-01T00:00:00Z",
            "app_metadata": {"provider": "email", "providers": ["email"]},
            "user_metadata": {"first_name": first, "last_name": last, "full_name": first + " " + last}}
    token = jwt.encode({"sub":uid, "aud":"authenticated", "role":"authenticated", "email":user["email"],
                        "iss":AUTH+"/auth/v1", "iat":now, "exp":now+3600}, KEY, algorithm="HS256")
    sessions.append({"access_token":token,"refresh_token":"unused-loopback-fixture",
                     "expires_in":3600,"expires_at":now+3600,"token_type":"bearer","user":user})

class Auth(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send_json(self, status, obj):
        data=json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/fixture/sessions":
            self.send_json(200, sessions)
        elif self.path == "/auth/v1/user":
            token = self.headers.get("Authorization","").removeprefix("Bearer ")
            for s in sessions:
                if token == s["access_token"] and self.headers.get("apikey") == PUBLISH:
                    print("Fixture auth validated", "django" if "Python-urllib" in self.headers.get("User-Agent","") else "browser-server", flush=True)
                    self.send_json(200, s["user"])
                    return
            print("Fixture auth denied; bearer/header present:", bool(token), bool(self.headers.get("apikey")), flush=True)
            self.send_json(401,{"msg":"fixture token denied"})
        else:
            self.send_json(404,{"msg":"not implemented in loopback fixture"})

class SyntheticSocket:
    def __init__(self):
        sound = b"".join(struct.pack("<h", int(1500*math.sin(2*math.pi*i*440/24000))) for i in range(96000 if os.environ.get("AMARIS_E2E_WATCH") == "1" else 9600))
        self.events=iter([{"type":"session.created"},{"type":"session.updated"},
            {"type":"response.created","response":{"id":"loopback-response"}},
            *[{"type":"response.output_audio.delta","response_id":"loopback-response",
               "delta":base64.b64encode(sound[i:i+19200]).decode()} for i in range(0,len(sound),19200)],
            {"type":"response.done","response":{"id":"loopback-response","status":"completed"}}])

    def send(self, payload):
        action=json.loads(payload)
        assert action["type"] in ("session.update","response.create")
        if action["type"]=="response.create":
            response=action["response"]
            assert response["conversation"]=="none" and response["output_modalities"]==["audio"]
            assert response["input"][0]["content"][0]["text"]

    def settimeout(self, _seconds):
        pass

    def recv(self):
        return json.dumps(next(self.events))

    def close(self, **_kwargs):
        pass

_first_ocr = True


def synthetic_ocr(path,payload,**_kwargs):
    global _first_ocr
    assert path=="responses" and payload["store"] is False
    parts=payload["input"][0]["content"]
    assert any(p.get("image_url","").startswith("data:image/jpeg;base64,") for p in parts)
    answers=json.loads(STATE.read_text())
    assert len(answers)==5 and all(type(x) is int for x in answers)
    readings=[{"number":i,"final":x,"clear":True} for i,x in enumerate(answers,1)]
    if _first_ocr and os.environ.get("AMARIS_E2E_LIVE_MONITOR") == "1":
        readings[-1] = {"number":5,"final":None,"clear":False}
        _first_ocr = False
    return json.dumps({"status":"completed","output":[{"type":"message","content":[
        {"type":"output_text","text":json.dumps({"answers":readings})},
    ]}]}).encode()

def synthetic_pdf_solver(path, payload, **_kwargs):
    """Recognise only the release worksheet; no request can fall through to a provider."""
    from io import BytesIO
    from pypdf import PdfReader

    assert path == "responses" and payload["store"] is False
    parts = payload["input"][0]["content"]
    supplied = [part for part in parts if part.get("type") == "input_file"]
    assert len(supplied) == 1 and supplied[0]["filename"] == "selected-maths-pages.pdf"
    pdf = PdfReader(BytesIO(base64.b64decode(supplied[0]["file_data"].split(",", 1)[1])))
    assert len(pdf.pages) == 1 and pdf.pages[0].extract_text().strip() == "Solve 3x + 2 = 17"
    assert not any(word in pdf.pages[0].extract_text() for word in ("cover", "appendix"))
    data = {
        "status": "solved", "question": "Solve 3x + 2 = 17", "answer": "x = 5", "answer_latex": "x=5",
        "check": "3 times 5 plus 2 gives 17.", "clarification": "", "steps": [
            {"title": "Subtract 2", "explanation": "Subtract 2 from both sides.",
             "board": "3x = 15", "latex": "3x=15", "narration": "Subtract two from both sides."},
            {"title": "Divide by 3", "explanation": "Divide both sides by 3.",
             "board": "x = 5", "latex": "x=5", "narration": "Divide by three to get five."},
        ],
    }
    return json.dumps({"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(data)}]}]}).encode()


def no_paid_provider(*args,**kwargs):
    raise AssertionError("Non-fixture provider calls are not permitted here")

def serve():
    auth=ThreadingHTTPServer(("127.0.0.1",3002),Auth)
    threading.Thread(target=auth.serve_forever,daemon=True).start()
    moto=ThreadedMotoServer(ip_address="127.0.0.1",port=3004,verbose=False)
    moto.start()
    store=boto3.client("s3",endpoint_url=S3,region_name="us-east-1",aws_access_key_id="fixture",
                       aws_secret_access_key="fixture",config=Config(s3={"addressing_style":"path"},proxies={}))
    store.create_bucket(Bucket=BUCKET)
    store.put_public_access_block(Bucket=BUCKET,PublicAccessBlockConfiguration={
        "BlockPublicAcls":True,"IgnorePublicAcls":True,"BlockPublicPolicy":True,"RestrictPublicBuckets":True,
    })
    from django.core.asgi import get_asgi_application
    app=get_asgi_application()
    from django.utils import timezone
    from content import math_activity_views, math_tutor_realtime, math_tutor_vault, math_tutor_views
    from content.models import Course, CourseCategory, Enrollment, Payment, StudentRecord
    if os.environ.get("AMARIS_E2E_LIVE_MONITOR") == "1":
        from django.contrib.auth import get_user_model
        get_user_model().objects.create_superuser(
            username="monitor-fixture",
            email="monitor-fixture@example.test",
            password="loopback-only-admin-fixture-123",
        )
    group=CourseCategory.objects.create(name="Fixture mathematics",slug="fixture-mathematics")
    course=Course.objects.create(category=group,title="Fixture classroom",slug="fixture-classroom",price=100)
    for session in sessions[:2]:
        u=session["user"]
        learner=StudentRecord.objects.create(supabase_user_id=u["id"],email=u["email"],
                                              first_name=u["user_metadata"]["first_name"],last_name=u["user_metadata"]["last_name"])
        Enrollment.objects.create(student=learner,course=course,status=Enrollment.Status.ACTIVE)
        Payment.objects.create(student=learner,course=course,status=Payment.Status.PAID,provider=Payment.Provider.PAYFAST,
            reference=f"synthetic-classroom-test-{learner.pk}",amount=100,paid_at=timezone.now(),gateway_verified_at=timezone.now())
    math_activity_views.provider=synthetic_ocr
    math_tutor_views.provider = synthetic_pdf_solver if os.environ.get("AMARIS_E2E_RELEASE") == "1" else no_paid_provider
    def ws(url, **kwargs):
        assert url=="wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini"
        assert kwargs["header"]==["Authorization: Bearer no-provider-synthetic-fixture"]
        return SyntheticSocket()
    math_tutor_realtime.websocket.create_connection=ws
    math_activity_views.s3=lambda:store
    math_tutor_vault.s3=lambda:store
    try:
        uvicorn.run(app,host="127.0.0.1",port=3001,access_log=True,log_level="info")
    finally:
        auth.shutdown()
        moto.stop()

if __name__=="__main__":
    serve()
