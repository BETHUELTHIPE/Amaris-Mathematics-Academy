"""Staging-only homework migration, actual storage acceptance, and singleton upgrade."""

import copy
import json
import os
from pathlib import Path
import runpy
import sys
import time

import boto3

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
BASE_JOB = "amaris-ecs-staging-singleton-jobs:11"
BUCKET = f"amaris-staging-homework-{ACCOUNT}-{REGION}"
RELEASE = "269bd65b4c568ece8c6cb470296c79f17538a905"
REPOSITORY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend"
SESSION = boto3.Session(region_name=REGION)
ECS = SESSION.client("ecs")
HERE = Path(__file__).resolve().parent


def verify_account():
    assert SESSION.client("sts").get_caller_identity()["Account"] == ACCOUNT


def configure_homework(container):
    values = {"AMARIS_HOMEWORK_S3_BUCKET": BUCKET, "AMARIS_HOMEWORK_S3_REGION": REGION}
    assert not any(s["name"] in values for s in container.get("secrets", []))
    container["environment"] = [row for row in container.get("environment", []) if row["name"] not in values]
    container["environment"] += [{"name": name, "value": value} for name, value in values.items()]


def service(name):
    svc, = ECS.describe_services(cluster=CLUSTER, services=[name], include=["TAGS"])["services"]
    assert svc["status"] == "ACTIVE"
    return svc


def definition(arn):
    data = ECS.describe_task_definition(taskDefinition=arn)["taskDefinition"]
    assert data["family"].startswith("amaris-ecs-staging-")
    assert data["networkMode"] == "awsvpc" and data["runtimePlatform"]["cpuArchitecture"] == "ARM64"
    allowed = ECS.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    return {k: copy.deepcopy(v) for k, v in data.items() if k in allowed and v is not None}


MIGRATION = r'''
import hashlib
import os
import uuid
from datetime import timedelta
from decimal import Decimal
import boto3
import django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.storage import storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from content.authentication import SupabaseStudentPrincipal
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.homework_views import StudentHomeworkView, TutorHomeworkDownloadView
from content.services.homework_storage import replicate_one, read_verified
from content.tutor_academic_models import TutorAcademicRecord

assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
assert connection.vendor == "postgresql"
assert settings.HOMEWORK_S3_BUCKET.startswith("amaris-staging-homework-")
assert os.environ["RELEASE_GIT_SHA"] == "269bd65b4c568ece8c6cb470296c79f17538a905"
identity = boto3.Session().client("sts").get_caller_identity()
assert identity["Account"] == "110156539003" and ":assumed-role/amaris-staging-course-media-MediaTaskRole-" in identity["Arn"]
with connection.cursor() as cursor:
    cursor.execute("SET lock_timeout = '4s'")
    cursor.execute("SET statement_timeout = '45s'")
    cursor.execute("SELECT pg_try_advisory_lock(hashtext('amaris-homework-staging-migration'))")
    assert cursor.fetchone()[0], "A staging migration is already running"
expected = ("0027_tutor_academic_records", "0028_homework_zoom_evidence", "0029_homework_primary_secondary")
executor = MigrationExecutor(connection)
plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
names = tuple(m.name for m, backward in plan if m.app_label == "content" and not backward)
assert len(plan) == len(names) and names in (expected, expected[1:], expected[2:], ()), "Unexpected migration plan"
call_command("migrate", interactive=False, verbosity=1)
call_command("migrate", check_unapplied=True, interactive=False, verbosity=0)
with connection.cursor() as cursor:
    cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.content_tutoracademicrecord'::regclass")
    assert cursor.fetchone()[0]
    for role in ("anon", "authenticated"):
        cursor.execute("SELECT has_table_privilege(%s, 'public.content_tutoracademicrecord', 'SELECT,INSERT,UPDATE,DELETE')", [role])
        assert not cursor.fetchone()[0]
print("PASS: staging migrations 0027–0029 applied; RLS and denied direct client grants verified.", flush=True)
# Use the actual Django upload and download handlers against real AWS and
# Supabase. All synthetic booking/student database rows are rolled back.
factory = APIRequestFactory()
primary, secondary = storages["homework_primary"], storages["homework_secondary"]
key = None
response = None
data = b"Amaris private staging homework acceptance"
try:
    with transaction.atomic():
        tag = uuid.uuid4().hex
        tutor = get_user_model().objects.create_user(username="qa-homework-" + tag)
        student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email=tag+"@example.test", first_name="QA", last_name="Homework")
        now = timezone.now()
        slot = TutorAvailabilitySlot.objects.create(tutor=tutor, programme="caps", subject="mathematics", level="Grade 12",
            starts_at=now-timedelta(hours=3), ends_at=now-timedelta(hours=2), zoom_join_url="https://zoom.us/j/12345678901")
        booking = LiveClassBooking.objects.create(reference="qa-hw-"+tag, idempotency_key="qa-hw-"+tag, student=student, slot=slot,
            programme=slot.programme, subject=slot.subject, level=slot.level, topic="Algebra", amount=Decimal("250"),
            status=LiveClassBooking.Status.CONFIRMED, gateway_verified_at=now)
        record = TutorAcademicRecord.objects.create(booking=booking, recorded_by=tutor, homework="assigned")
        principal = SupabaseStudentPrincipal(student=student, supabase_user_id=str(student.supabase_user_id), email=student.email)
        request = factory.post("/homework/", {"file": SimpleUploadedFile("qa-homework.txt", data)}, format="multipart", secure=True)
        force_authenticate(request, user=principal)
        upload = StudentHomeworkView.as_view()(request, reference=booking.reference)
        assert upload.status_code == 201, "Actual staging homework upload failed"
        record.refresh_from_db()
        key = record.homework_file.name
        expected_hash = hashlib.sha256(data).hexdigest()
        assert record.homework_primary_at and record.homework_sha256 == expected_hash and record.homework_backup_at is None
        assert read_verified(primary, key, expected_hash) == data
        assert replicate_one(record.pk)
        record.refresh_from_db()
        assert record.homework_backup_at and read_verified(secondary, key, expected_hash) == data
        request = factory.get("/homework/", secure=True)
        force_authenticate(request, user=tutor)
        response = TutorHomeworkDownloadView.as_view()(request, reference=booking.reference)
        assert response.status_code == 200 and b"".join(response.streaming_content) == data
        transaction.set_rollback(True)
    print("PASS: real AWS-first Django upload, actual Supabase secondary replication, tutor download and matching SHA-256.", flush=True)
finally:
    if response:
        response.close()
    if key:
        for storage in (primary, secondary):
            storage.delete(key)
print("PASS: synthetic booking and student rows rolled back; test objects deleted.", flush=True)
'''


def migrate_and_verify(candidate, network):
    verify_account()
    assert service(WEB)["taskDefinition"].endswith("/amaris-ecs-staging-alb-web:29")
    assert service(JOBS)["desiredCount"] == service(JOBS)["runningCount"] == 0
    task = definition(candidate)
    task["family"] = "amaris-ecs-staging-homework-migrate"
    backend, = [c for c in task["containerDefinitions"] if c["name"] == "backend"]
    for key in ("healthCheck", "portMappings", "dependsOn", "links"):
        backend.pop(key, None)
    backend["command"] = ["python", "-c", MIGRATION]
    task["containerDefinitions"] = [backend]
    revision = ECS.register_task_definition(**task, tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"homework-migration"},{"key":"ReleaseGitSha","value":RELEASE}])["taskDefinition"]["taskDefinitionArn"]
    reply = ECS.run_task(cluster=CLUSTER, taskDefinition=revision, launchType="EC2", networkConfiguration=network, count=1, startedBy=f"homework-{os.environ['GITHUB_RUN_ID']}")
    assert not reply["failures"] and len(reply["tasks"]) == 1
    arn = reply["tasks"][0]["taskArn"]
    deadline = time.monotonic()+420
    try:
        while time.monotonic() < deadline:
            state, = ECS.describe_tasks(cluster=CLUSTER, tasks=[arn])["tasks"]
            if state["lastStatus"] == "STOPPED":
                container, = state["containers"]
                assert container.get("exitCode") == 0, f"Migration/acceptance task failed: exit code {container.get('exitCode')}"
                print("PASS: isolated migration and genuine dual-provider storage acceptance task exited zero.", flush=True)
                return
            time.sleep(6)
        raise RuntimeError("Migration/acceptance task timed out.")
    finally:
        state, = ECS.describe_tasks(cluster=CLUSTER, tasks=[arn])["tasks"]
        if state["lastStatus"] != "STOPPED":
            ECS.stop_task(cluster=CLUSTER, task=arn, reason="Homework migration timeout")


def wait_jobs(revision, digest=None):
    deadline = time.monotonic()+480
    while time.monotonic() < deadline:
        svc = service(JOBS)
        if svc["taskDefinition"] == revision and svc["desiredCount"] == svc["runningCount"] == 1 and not svc["pendingCount"] and len(svc["deployments"]) == 1:
            arns = ECS.list_tasks(cluster=CLUSTER, serviceName=JOBS, desiredStatus="RUNNING")["taskArns"]
            if len(arns) == 1:
                row, = ECS.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"]
                if row["taskDefinitionArn"] == revision and {c["name"] for c in row["containers"] if c["healthStatus"] == "HEALTHY" and c["lastStatus"] == "RUNNING" and (digest is None or c.get("imageDigest") == digest)} == {"celery-worker","celery-beat"}:
                    return row
        time.sleep(7)
    raise RuntimeError("Singleton worker and Beat failed health verification")


def update_jobs():
    verify_account()
    live = service(WEB)
    assert live["taskDefinition"] == os.environ["CANDIDATE_TASK"] and live["runningCount"] == 2
    prior = service(JOBS)
    old = prior["taskDefinition"]
    assert old.endswith("/"+BASE_JOB)
    assert prior["deploymentConfiguration"]["minimumHealthyPercent"] == 0 and prior["deploymentConfiguration"]["maximumPercent"] == 100
    assert prior["desiredCount"] == 1
    wait_jobs(old)
    digest = SESSION.client("ecr").describe_images(repositoryName="amaris-staging-frontend", imageIds=[{"imageTag":f"ecs-only-backend-{RELEASE}"}])["imageDetails"][0]["imageDigest"]
    task = definition(old)
    assert task["taskRoleArn"] == f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-celery-xray"
    helper = runpy.run_path(str(HERE/"ecs-release.py"))
    for container in task["containerDefinitions"]:
        assert container["name"] in {"celery-worker","celery-beat"}
        helper["tracing_container"](container, REPOSITORY+"@"+digest, RELEASE)
        configure_homework(container)
    new = ECS.register_task_definition(**task,tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"homework-worker-beat"},{"key":"ReleaseGitSha","value":RELEASE}])["taskDefinition"]["taskDefinitionArn"]
    ECS.update_service(cluster=CLUSTER, service=JOBS, taskDefinition=new)
    try:
        wait_jobs(new, digest)
    except BaseException:
        ECS.update_service(cluster=CLUSTER, service=JOBS, taskDefinition=old)
        wait_jobs(old)
        raise
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
        env.write(f"JOBS_TASK={new}\n")
    print("PASS: one Celery worker and one Beat are healthy on the exact homework release digest.", flush=True)


def recover():
    verify_account()
    svc = service(JOBS)
    arn = svc["taskDefinition"]
    if arn.endswith("/"+BASE_JOB):
        runpy.run_path(str(HERE/"ecs-existing-host-rollout.py"))["restore_jobs"]()
    else:
        tags = ECS.describe_task_definition(taskDefinition=arn, include=["TAGS"])["tags"]
        assert {x["key"]:x["value"] for x in tags}.get("ReleaseGitSha") == RELEASE
        wait_jobs(arn)
    print("PASS: staging singleton service recovered and healthy.")


if __name__ == "__main__":
    {"jobs":update_jobs,"recover":recover}[sys.argv[1]]()
