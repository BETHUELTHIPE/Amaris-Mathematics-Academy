import hashlib
import json
import re
from uuid import UUID
import boto3

inherit_staging_gunicorn()
import django
django.setup()
from django.conf import settings
from content.models import StudentRecord, VideoAsset
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from content.library_models import LibraryResource
from content.services.course_media import s3_client
from botocore.exceptions import ClientError
from django.db import transaction

def checked_bucket(bucket, client):
    assert re.fullmatch(r"amaris[a-z0-9.-]*stag(?:ing)?[a-z0-9.-]+",bucket)
    assert not bucket.startswith(("prod","amaris-prod"))
    return bucket

def has_object(client,bucket,key):
    try:
        return client.head_object(Bucket=bucket,Key=key,ExpectedBucketOwner="110156539003")
    except ClientError as e:
        if str(e.response.get("Error",{}).get("Code")) in {"404","NoSuchKey","NotFound"}:
            return None
        raise

tag=PAYLOAD["tag"]
assert re.fullmatch(r"Tutor S3 QA [0-9a-f]{20}",tag)
action=PAYLOAD["action"]
if action=="preflight":
    raw=getattr(settings,"ACADEMY_MEDIA_BUCKET","") or ""
    video=checked_bucket(raw,s3_client()) if raw else ""
    engine=LibraryResource._meta.get_field("file").storage
    lib=""
    if engine.__class__.__module__.startswith("storages.backends.s3") and getattr(engine,"bucket_name",""):
        lib=checked_bucket(engine.bucket_name,engine.connection.meta.client)
    provider="aws_s3" if lib else "supabase" if "Supabase" in engine.__class__.__name__ else "local" if "FileSystem" in engine.__class__.__name__ else "unverified"
    print("AUDIT_JSON "+json.dumps({"video_bucket":video,"library_bucket":lib,"library_provider":provider}))
elif action in {"find_abandoned","remove_abandoned"}:
    from datetime import datetime,timezone
    from django.contrib.auth import get_user_model
    lower=datetime(2026,12,17,16,27,30,tzinfo=timezone.utc)
    upper=datetime(2026,12,17,16,34,0,tzinfo=timezone.utc)
    bucket=checked_bucket(settings.ACADEMY_MEDIA_BUCKET,s3_client())
    def own(row):
        t=re.fullmatch(r"Tutor S3 QA ([a-f0-9]{20}) video",row.title)
        assert t and row.submitted_by is not None
        u=row.submitted_by
        assert u.email==f"tutor-s3-audit-{t[1]}@amaris-staging.invalid"
        assert u.username=="qa-tutor-s3-"+t[1] and not u.is_superuser and not u.is_staff
        assert u.groups.filter(name="Tutors").exists()
        assert re.fullmatch(r"academy-media/videos/[0-9a-f]{32}\.mp4",row.aws_media_key)
        return {"id":str(row.pk),"bucket":bucket,"key":row.aws_media_key}
    candidates=VideoAsset.objects.filter(created_at__gte=lower,created_at__lt=upper,title__startswith="Tutor S3 QA ",provider="s3",is_published=False,submitted_by__email__endswith="@amaris-staging.invalid")
    if action=="find_abandoned":
        rows=list(candidates.select_related("submitted_by")[:5])
        assert len(rows)<=3
        print("AUDIT_JSON "+json.dumps({"items":[own(row) for row in rows]}))
    else:
        ref=PAYLOAD["item"]
        assert str(UUID(ref["id"]))==ref["id"]
        with transaction.atomic():
            row=candidates.select_for_update().get(pk=ref["id"])
            assert own(row)==ref
            owner=row.submitted_by
            assert not VideoAsset.objects.filter(submitted_by=owner).exclude(pk=row.pk).exists()
            assert not LibraryResource.objects.filter(uploaded_by=owner).exists()
            row.delete()
            owner.delete()
        print("AUDIT_JSON "+json.dumps({"clean":True}))
elif action in {"seed_identity","cleanup_identity"}:
    marker=tag.rsplit(" ",1)[-1]
    email=f"tutor-s3-audit-{marker}@amaris-staging.invalid"
    username="qa-tutor-s3-"+marker
    uid=PAYLOAD["user_id"]
    assert str(UUID(uid))==uid
    User=get_user_model()
    exact=User.objects.filter(username=username,email=email,is_superuser=False,is_staff=False)
    if action=="seed_identity":
        assert not User.objects.filter(email__iexact=email).exists()
        assert not User.objects.filter(username=username).exists()
        group=Group.objects.get(name="Tutors")
        with transaction.atomic():
            user=User.objects.create_user(username=username,email=email,first_name="Synthetic Tutor",last_name="QA",password=None)
            assert not user.is_staff and not user.is_superuser
            user.groups.add(group)
        print("AUDIT_JSON "+json.dumps({"seeded":True}))
    else:
        with transaction.atomic():
            assert not VideoAsset.objects.filter(submitted_by__in=exact).exists()
            assert not LibraryResource.objects.filter(uploaded_by__in=exact).exists()
            StudentRecord.objects.filter(supabase_user_id=uid,email=email).delete()
            exact.delete()
        assert not User.objects.filter(email__iexact=email).exists()
        assert not StudentRecord.objects.filter(supabase_user_id=uid).exists()
        print("AUDIT_JSON "+json.dumps({"clean":True}))
elif PAYLOAD["kind"]=="library":
    state=PAYLOAD["state"]
    rows=LibraryResource.objects.filter(title=tag+" document",resource_type="worksheet",is_published=False)
    if state.get("id"):
        assert str(UUID(state["id"]))==state["id"]
        rows=rows.filter(pk=state["id"])
    items=list(rows[:2])
    assert len(items)<=1
    if not items:
        assert action=="cleanup"
        print("AUDIT_JSON "+json.dumps({"clean":True}))
    else:
        row,=items
        assert row.uploaded_by_id and row.uploaded_by.groups.filter(name="Tutors").exists()
        engine=row.file.storage
        bucket=checked_bucket(engine.bucket_name,engine.connection.meta.client)
        assert bucket==state["bucket"]
        key=engine._normalize_name(row.file.name)
        assert re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*library/[a-f0-9]{32}\.txt",key)
        client=engine.connection.meta.client
        head=has_object(client,bucket,key)
        if head:
            obj=client.get_object(Bucket=bucket,Key=key,ExpectedBucketOwner="110156539003")
            assert obj["ContentLength"]==state["length"] and obj["ServerSideEncryption"] in ("AES256","aws:kms")
            with obj["Body"] as stream:
                data=stream.read(state["length"]+1)
            assert len(data)==state["length"] and hashlib.sha256(data).hexdigest()==state["digest"]
        if action=="verify":
            assert head
            print("AUDIT_JSON "+json.dumps({"verified":True,"key":key}))
        else:
            assert action=="cleanup"
            if head:
                args={"Bucket":bucket,"Key":key,"ExpectedBucketOwner":"110156539003"}
                if head.get("VersionId"):
                    args["VersionId"]=head["VersionId"]
                client.delete_object(**args)
                assert has_object(client,bucket,key) is None
            rows.delete()
            print("AUDIT_JSON "+json.dumps({"clean":True}))

else:
    assert PAYLOAD["kind"]=="video"
    state=PAYLOAD["state"]
    bucket=state["bucket"]
    assert bucket==settings.ACADEMY_MEDIA_BUCKET
    client=s3_client()
    key=state.get("key","")
    assert not key or re.fullmatch(r"academy-media/videos/[a-f0-9]{32}\.mp4",key)
    # The browser intercept hears the exact signed target emitted by this same
    # account in this attempt. It never accepts an operator-provided object key.
    sid=state.get("id")
    if sid:
        assert str(UUID(sid))==sid
    query=VideoAsset.objects.filter(pk=sid,title=tag+" video",provider="s3",aws_media_key=key,is_published=False) if sid and key else VideoAsset.objects.none()
    if action=="verify":
        row=query.get()
        assert row.submitted_by_id is not None and row.submitted_by.groups.filter(name="Tutors").exists()
        obj=client.get_object(Bucket=bucket,Key=key,ExpectedBucketOwner="110156539003")
        assert int(obj["ContentLength"])==state["length"] and obj["ContentType"]=="video/mp4" and obj["ServerSideEncryption"] in ("AES256","aws:kms")
        with obj["Body"] as stream:
            data=stream.read(state["length"]+1)
        assert len(data)==state["length"] and hashlib.sha256(data).hexdigest()==state["digest"]
        print("AUDIT_JSON "+json.dumps({"verified":True}))
    elif action=="cleanup":
        if key:
            head=has_object(client,bucket,key)
            if head:
                assert head["ContentLength"]==state["length"]
                obj=client.get_object(Bucket=bucket,Key=key,ExpectedBucketOwner="110156539003")
                with obj["Body"] as stream:
                    data=stream.read(state["length"]+1)
                assert hashlib.sha256(data).hexdigest()==state["digest"]
                args={"Bucket":bucket,"Key":key,"ExpectedBucketOwner":"110156539003"}
                if head.get("VersionId"):
                    args["VersionId"]=head["VersionId"]
                client.delete_object(**args)
                assert has_object(client,bucket,key) is None
        with transaction.atomic():
            if sid and VideoAsset.objects.filter(pk=sid).exists():
                assert query.count()==1
                query.delete()
        print("AUDIT_JSON "+json.dumps({"clean":True}))
    else:
        raise RuntimeError("Unknown staging fixture action")
