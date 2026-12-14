"""Synthetic payment fixture with genuine Stockholm S3 textbook bytes; no live DB or auth."""
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import boto3
from django.conf import settings
from django.urls import reverse
from rest_framework.test import APIClient
from storages.backends.s3 import S3Storage

from content.authentication import SupabaseStudentPrincipal
from content.library_models import LibraryResource
from content.models import Course, CourseCategory, Enrollment, Payment, StudentRecord

REGION = "eu-north-1"
ACCOUNT = "110156539003"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
PREFIXES = ("library/", "curriculum/", "textbooks/", "my-library/", "student-library/",
            "resources/", "public/library/", "public/curriculum/",
            "exam-preparations/", "exam-prep/", "my-exam-preparations/", "number-patterns/",
            "academy-library/", "education/", "knowledge/", "knowledge-base/", "caps/", "ncv/",
            "dbe/", "previous-papers/", "past-papers/", "number_patterns/", "resources/library/")


def download(url, limit):
    try:
        with urlopen(url, timeout=40) as stream:
            return stream.status, stream.headers.get("Content-Disposition", ""), stream.read(limit + 1)
    except HTTPError as exc:
        return exc.code, "", b""
    except OSError:
        return 0, "", b""


def main():
    assert os.environ["AWS_REGION"] == REGION
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    config=settings.DATABASES["default"]
    assert config["ENGINE"]=="django.db.backends.sqlite3" and config["NAME"]=="/tmp/amaris-download-isolated.sqlite3"
    s3=boto3.client("s3",region_name=REGION)
    assert s3.get_bucket_location(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT)["LocationConstraint"]==REGION
    catalog={}
    for prefix in PREFIXES:
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET,Prefix=prefix,ExpectedBucketOwner=ACCOUNT):
            for q in page.get("Contents",[]):
                key=q["Key"]
                if (key.casefold().endswith(".pdf") and 1024<=q["Size"]<=10*1024*1024 and
                    not re.search(r"@|fixture|canary|(?:^|/)(?:users|learners|students|submissions|uploads)(?:/|$)",key,re.I)):
                    catalog[key]=q
    refs={}
    for key,row in sorted(catalog.items(), key=lambda item:(item[1]["Size"],item[0])):
        name=key.casefold()
        if ("siyavula" in name or "textbook" in name or "learner" in name) and re.search(r"mathemat|math|wiskunde",name):
            refs.setdefault("textbook",row)
        if re.search(r"number[ /_-]*(?:patterns?|sequences?)|getal[ /_-]*patrone",name):
            refs.setdefault("number_patterns",row)
    assert "textbook" in refs,"No bounded staged textbook PDF found in the reviewed teaching prefixes"

    category=CourseCategory.objects.create(name="Download QA",slug="download-qa-only")
    course=Course.objects.create(category=category,title="Synthetic Mathematics",slug="qa-student-download",
                                 short_description="QA only",description="QA only",curriculum="CAPS",
                                 academic_level="Grade 12",price="250.00",status=Course.Status.PUBLISHED)
    paid, unpaid=[StudentRecord.objects.create(supabase_user_id=uuid.uuid4(),email=f"{kind}@example.test",
                         first_name="Synthetic",last_name=kind.title())
                  for kind in ("paid-student","unpaid-student")]
    activation=Enrollment.objects.create(student=paid,course=course,status=Enrollment.Status.ACTIVE)
    stamp=datetime.now(timezone.utc)
    Payment.objects.create(
        student=paid,course=course,enrollment=activation,provider=Payment.Provider.PAYFAST,
        reference="download-qa-fixture-no-provider",amount=course.price,status=Payment.Status.PAID,
        paid_at=stamp,gateway_verified_at=stamp,verification_source="synthetic-fixture")
    assert not unpaid.payments.exists() and not unpaid.enrollments.exists()
    storage=S3Storage(bucket_name=BUCKET,region_name=REGION,default_acl=None,
                      querystring_auth=True,querystring_expire=300,addressing_style="virtual")
    LibraryResource._meta.get_field("file").storage=storage
    client=APIClient(HTTP_HOST="localhost")
    evidence=[]
    for label,row in sorted(refs.items()):
        key=row["Key"]
        obj=s3.get_object(Bucket=BUCKET,Key=key,ExpectedBucketOwner=ACCOUNT)
        with obj["Body"] as stream:
            expected=stream.read(row["Size"]+1)
        assert expected.startswith(b"%PDF-") and len(expected)==row["Size"]
        name="stage-test-textbook.pdf" if label=="textbook" else "stage-test-number-patterns.pdf"
        record=LibraryResource.objects.create(title=f"Download acceptance {label}",description="Synthetic DB pointer",
                 resource_type=LibraryResource.Kind.TEXTBOOK,subject="Mathematics",level="Synthetic acceptance",
                 file=key,original_name=name,size_bytes=len(expected),content_type="application/pdf",
                 is_published=True,sharing_permitted=True)
        route=reverse("student-library-download",args=[record.pk])
        out={"category":label,"s3_bytes":len(expected)}
        for party,student in (("paid",paid),("unpaid",unpaid),("signed_out",None)):
            if student:
                client.force_authenticate(user=SupabaseStudentPrincipal(student,str(student.supabase_user_id),student.email))
            else:
                client.force_authenticate(user=None)
            response=client.get(route,secure=True)
            out[party+"_http"]=response.status_code
            if response.status_code==302:
                u=urlsplit(response["Location"])
                assert u.scheme=="https" and u.hostname in {
                    f"{BUCKET}.s3.amazonaws.com",f"{BUCKET}.s3.{REGION}.amazonaws.com",
                }
                qs=parse_qs(u.query)
                assert qs.get("X-Amz-Expires")==["300"] and "X-Amz-Signature" in qs
                # Normal paid download gets the real file; if unauthorized response issues
                # a URL, status alone is sufficient evidence. Don't use that link.
                if party=="paid":
                    status,disposition,body=download(response["Location"],len(expected))
                    out["paid_s3_http"]=status
                    out["paid_exact_bytes"]=status==200 and hashlib.sha256(body).digest()==hashlib.sha256(expected).digest()
                    out["attachment_filename_correct"]=name in disposition
                    status,_,_=download(u._replace(query="",fragment="").geturl(),0)
                    out["unsigned_s3_http"]=status
            elif response.status_code==200 and party=="paid" and response.streaming:
                data=b"".join(response.streaming_content)
                out["paid_exact_bytes"]=data==expected
        record.is_published=False
        record.save(update_fields=["is_published"])
        client.force_authenticate(user=SupabaseStudentPrincipal(paid,str(paid.supabase_user_id),paid.email))
        out["unpublished_paid_http"]=client.get(route,secure=True).status_code
        evidence.append(out)
    print("STUDENT_DOWNLOAD_EVIDENCE",json.dumps(evidence,sort_keys=True),flush=True)
    print("NUMBER_PATTERNS_STANDALONE_PDF_FOUND", "number_patterns" in refs, flush=True)
    assert all(v.get("paid_exact_bytes") and v.get("attachment_filename_correct") and v.get("unsigned_s3_http") in {403,404}
               and v["signed_out_http"] in {401,403} and v["unpublished_paid_http"]==404 for v in evidence)
    assert all(v["unpaid_http"] in {401,403,404} for v in evidence),"Paid-only Library requirement did not pass."


if __name__=="__main__":
    main()
