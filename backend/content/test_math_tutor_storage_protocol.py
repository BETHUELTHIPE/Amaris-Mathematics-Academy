"""Combined classroom acceptance over actual boto3/S3 wire calls to loopback Moto.

No AWS resources, real credentials, child records, live OCR/TTS, or network AI requests.
This module is run explicitly by its dedicated CI workflow.
"""

import io
import json
import subprocess
import uuid
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

import boto3
from asgiref.sync import async_to_sync
from botocore.config import Config
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_models import MathTutorActivity
from .math_tutor_assets import MathTutorAsset
from .math_tutor_vault import PART_SIZE
from .models import Course, CourseCategory, Enrollment, Payment, StudentRecord

BUCKET = "synthetic-private-classroom"
OCR = "content.math_activity_views.provider"


@skipUnless(find_spec("moto") is not None, "Dedicated Moto S3 wire test dependencies are not installed")
@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_ACTIVITY_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="local-fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="local-fixture",
    AMARIS_MATH_TUTOR_S3_BUCKET=BUCKET,
)
class ClassroomStorageWireTests(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from moto.server import ThreadedMotoServer

        cls.server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
        cls.server.start()
        cls.addClassCleanup(cls.server.stop)
        host, port = cls.server.get_host_and_port()
        cls.endpoint = f"http://{host}:{port}"
        cls.wire = boto3.client(
            "s3",
            endpoint_url=cls.endpoint,
            region_name="us-east-1",
            aws_access_key_id="synthetic",
            aws_secret_access_key="synthetic",
            config=Config(s3={"addressing_style": "path"}, proxies={}),
        )
        cls.addClassCleanup(cls.wire.close)
        cls.wire.create_bucket(Bucket=BUCKET)
        cls.wire.put_public_access_block(
            Bucket=BUCKET,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )

    def setUp(self):
        course = Course.objects.create(
            category=CourseCategory.objects.create(name="QA maths", slug="qa-maths"),
            title="QA maths",
            slug="qa-maths",
            price=100,
        )
        self.owner, self.other, self.unpaid = [
            StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email=f"wire-{i}@example.test")
            for i in range(3)
        ]
        for student in (self.owner, self.other):
            Enrollment.objects.create(student=student, course=course, status=Enrollment.Status.ACTIVE)
            Payment.objects.create(
                student=student,
                course=course,
                reference=f"synthetic-{student.pk}",
                provider=Payment.Provider.PAYFAST,
                status=Payment.Status.PAID,
                amount=100,
                paid_at=timezone.now(),
                gateway_verified_at=timezone.now(),
            )
        for path in ("content.math_tutor_vault.s3", "content.math_activity_views.s3"):
            item = patch(path, return_value=self.wire)
            item.start()
            self.addCleanup(item.stop)
        self.sign_in(self.owner)

    def sign_in(self, user):
        self.client.force_authenticate(
            user=None if user is None else SupabaseStudentPrincipal(user, str(user.supabase_user_id), user.email)
        )

    def post(self, name, data, *args):
        return self.client.post(reverse(name, args=args), data, format="json", secure=True)

    def pull_s3(self, key):
        with closing(self.wire.get_object(Bucket=BUCKET, Key=key)["Body"]) as stream:
            return stream.read()

    def upload(self, body, mime, *, kind="source", multipart=False, **extra):
        result = self.post(
            "student-math-vault",
            {"kind": kind, "mime": mime, "size": len(body), "grade": "grade-10", "topic": "linear-equations", **extra},
        )
        self.assertEqual(result.status_code, 201, result.data)
        self.assertNotIn("key", result.data)
        aid = result.data["id"]
        if multipart:
            self.assertGreater(len(body), PART_SIZE)
        for offset in range(0, len(body), PART_SIZE):
            p = self.client.put(
                reverse("student-math-vault-part", args=[aid, offset // PART_SIZE + 1]),
                body[offset : offset + PART_SIZE],
                content_type="application/octet-stream",
                secure=True,
            )
            self.assertEqual(p.status_code, 204, p.content)
            if multipart and offset == 0:
                early = self.post("student-math-vault-finish", {}, aid)
                self.assertEqual(early.status_code, 400, early.data)
        for _ in range(2):
            finish = self.post("student-math-vault-finish", {}, aid)
            self.assertEqual(finish.status_code, 200, finish.data)
        db = MathTutorAsset.objects.get(pk=aid)
        self.assertEqual(self.pull_s3(db.key), body)
        self.assertEqual(self.wire.head_object(Bucket=BUCKET, Key=db.key)["ServerSideEncryption"], "AES256")
        return db

    @staticmethod
    def fake_ocr(readings, unclear=False):
        answers = [
            {"number": n, "final": None if unclear and n == 2 else answer, "clear": not (unclear and n == 2)}
            for n, answer in enumerate(readings, 1)
        ]
        return json.dumps(
            {
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": json.dumps({"answers": answers})}]}
                ],
            }
        ).encode()

    def test_photo_assignment_corrected_pdf_and_private_video_use_s3_wire(self):
        data = {"attempt": str(uuid.uuid4()), "track": "caps-mathematics", "level": "10", "topic": "linear-equations"}
        self.sign_in(self.unpaid)
        self.assertEqual(self.post("student-math-activities", data).status_code, 403)
        self.sign_in(self.owner)
        issued = self.post("student-math-activities", data)
        self.assertEqual(issued.status_code, 201, issued.data)
        row = MathTutorActivity.objects.get(pk=issued.data["id"])
        answers = [item["answer"] for item in row.rubric]
        answers[-1] += 1
        jpeg = io.BytesIO()
        image = Image.new("RGB", (480, 630), "white")
        draw = ImageDraw.Draw(image)
        for i, answer in enumerate(answers, 1):
            draw.text((52, 75 * i), f"{i}. x = {answer}", fill="black", font=ImageFont.load_default(size=32))
        image.save(jpeg, "JPEG")
        with patch("content.math_tutor_vault.reserve_usage"), patch("content.math_activity_views.reserve_usage"):
            photo = self.upload(jpeg.getvalue(), "image/jpeg")
            with patch(OCR, side_effect=[self.fake_ocr(answers, True), self.fake_ocr(answers)]) as ai:
                payload = {"activity": str(row.pk), "photo": str(photo.pk)}
                bad = self.post("student-math-activity-mark", payload)
                self.assertEqual(bad.status_code, 422, bad.data)
                row.refresh_from_db()
                self.assertIsNone(row.earned_marks)
                scored = self.post("student-math-activity-mark", payload)
                self.assertEqual(scored.status_code, 200, scored.data)
                self.assertEqual((scored.data["earned_marks"], scored.data["passed"]), (4, True))
                self.assertFalse(ai.call_args.args[1]["store"])
                self.assertEqual(ai.call_args.args[1]["input"][0]["content"][1]["type"], "input_image")
                self.assertNotIn(self.owner.email, str(ai.call_args.args[1]))
            self.assertEqual(
                self.client.get(reverse("student-math-activity-pdf", args=[row.pk]), secure=True).status_code, 400
            )
            corrections = self.post("student-math-activity-corrections", {"activity": str(row.pk)})
            self.assertEqual([m["number"] for m in corrections.data["mistakes"]], [5])
            pdf = reverse("student-math-activity-pdf", args=[row.pk])
            response = self.client.get(pdf, secure=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response.headers["Cache-Control"])
            pages = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages)
            self.assertIn("Result: 4/5", pages)
            self.assertIn("Submitted work", pages)
            token = corrections.data["solution_token"]
            generation = self.post(
                "student-math-tutor-generation", {"attempt": str(uuid.uuid4()), "solution_token": token}
            )
            self.assertEqual(generation.status_code, 201, generation.data)
            with TemporaryDirectory() as d:
                p = Path(d, "lesson.mp4")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=c=white:s=320x180:r=6:d=1",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(p),
                    ],
                    check=True,
                    timeout=15,
                )
                clip = p.read_bytes()
            # A valid MP4 free-space atom makes this genuine, decodable clip cross the multipart boundary.
            atom_length = PART_SIZE + 1
            clip += atom_length.to_bytes(4, "big") + b"free" + b"\x00" * (atom_length - 8)
            asset = self.upload(
                clip,
                "video/mp4",
                kind="lesson",
                multipart=True,
                solution_token=token,
                generation_id=generation.data["generation_id"],
            )
        watch = reverse("student-math-vault-watch", args=[asset.pk])
        for actor, status in ((self.other, 404), (None, None)):
            self.sign_in(actor)
            allowed = (status,) if status else (401, 403)
            self.assertIn(self.client.get(watch, secure=True).status_code, allowed)
            self.assertIn(self.client.get(pdf, secure=True).status_code, allowed)
        self.sign_in(self.owner)
        part = self.client.get(watch, HTTP_RANGE=f"bytes={PART_SIZE-2}-{PART_SIZE+2}", secure=True)
        self.assertEqual(part.status_code, 206)
        self.assertNotIn("Location", part.headers)

        async def read():
            return b"".join([piece async for piece in part.streaming_content])

        self.assertEqual(async_to_sync(read)(), clip[PART_SIZE - 2 : PART_SIZE + 3])
        objects = self.wire.list_objects_v2(Bucket=BUCKET)["Contents"]
        keys = [obj["Key"] for obj in objects]
        for suffix in (".assignment.json", ".activity.json", ".corrections.pdf"):
            (key,) = [k for k in keys if k.endswith(suffix)]
            self.assertIn(str(row.pk), key)
            self.assertNotIn("@", key)
            self.assertEqual(self.wire.head_object(Bucket=BUCKET, Key=key)["ServerSideEncryption"], "AES256")
            if suffix == ".activity.json":
                self.assertEqual(json.loads(self.pull_s3(key))["earned_marks"], 4)
            if suffix == ".corrections.pdf":
                self.assertEqual(self.pull_s3(key), response.content)
        self.assertTrue(
            all(self.wire.get_public_access_block(Bucket=BUCKET)["PublicAccessBlockConfiguration"].values())
        )
        acl = self.wire.get_object_acl(Bucket=BUCKET, Key=asset.key)
        self.assertTrue(all(g["Grantee"]["Type"] == "CanonicalUser" for g in acl["Grants"]))
