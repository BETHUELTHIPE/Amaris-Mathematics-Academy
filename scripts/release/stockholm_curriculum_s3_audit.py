"""Read-only academic storage audit, restricted to Stockholm staging objects."""
import collections
import json
import os
import re
from pathlib import PurePosixPath

import boto3
from botocore.exceptions import ClientError

REGION = "eu-north-1"
ACCOUNT = "110156539003"
SUFFIXES = {".pdf", ".epub"}
BUCKET_RE = re.compile(r"(?:library|curricul|knowledge|caps|academic|student|public|cms|content|asset|media|math.?tutor)")
DEDICATED_RE = re.compile(r"(?:curricul|knowledge|textbook|exam-paper|library)")
STAGING_RE = re.compile(r"(?:^|[-_])stag(?:e|ing)(?:$|[-_])")
PROD_RE = re.compile(r"(?:^|[-_])prod(?:uction)?(?:$|[-_])")
PERSONAL_PREFIX = re.compile(r"(?:^|/)(?:profiles?|students|student-files|uploads?|submissions?|users?|homework|guardian|learners|student-private)(?:/|$)", re.I)
PREFIXES = (
    "library/", "my-library/", "private-library/", "student-library/", "academics/", "academy-library/",
    "academic-library/", "education/", "knowledge/", "knowledge-base/", "ai-tutor-knowledge/",
    "curriculum/", "curriculum-sources/", "resources/", "teaching-materials/", "learning-materials/",
    "textbooks/", "books/", "siyavula/", "exam-preparations/", "my-exam-preparations/", "exam-prep/",
    "past-papers/", "previous-papers/", "question-papers/", "exam-papers/", "exams/", "memos/",
    "marking-guidelines/", "caps/", "ncv/", "ieb/", "tvet/", "uploads/library/", "cms/library/",
    "public/library/", "public/curriculum/", "student-private/library/", "student_private/library/",
    "resource-assets/", "library_assets/", "student_library/", "student-resources/", "downloads/",
)
ALLOWED_PERSONAL_WRAPPER = re.compile(r"^(?:student-private|uploads)/library/")
ACADEMIC = re.compile(r"(?:math(?:ematics|ematical)?|grade[-_ /]*(?:[7-9]|1[0-2])\b|siyavula|nsc|caps|ncv|ieb|tvet)")
MEMO = re.compile(r"(?:memo|memorand|marking[ _-]*(?:guideline|scheme|memo)|answer[ _-]*key)")
EXAM = re.compile(r"(?:past[ _-]*paper|question[ _-]*paper|exam[ _-]*(?:prep|paper)|(?:^|[/_ -])p(?:aper[ _-]*)?[12](?:$|[/_ .-])|/(?:exams|past-papers|previous-papers|exam-papers|question-papers)/)")
BOOK = re.compile(r"(?:text[ _-]*book|siyavula|learner[ _-]*(?:book|guide)|(?:^|/)(?:books|textbooks|text-books)/)")
ACADEMIC_META = re.compile(r"^(?:library|curriculum|archive|source)[_ -]?(?:manifest|catalog(?:ue)?|index).*\.(?:json|csv)$")


def code(exc):
    return str(exc.response.get("Error",{}).get("Code","Unknown"))


def stage_bucket(s3, item):
    name=item["Name"]
    if not name.startswith("amaris") or not BUCKET_RE.search(name) or PROD_RE.search(name):
        return False
    try:
        if s3.get_bucket_location(Bucket=name, ExpectedBucketOwner=ACCOUNT)["LocationConstraint"] != REGION:
            return False
    except ClientError as exc:
        print("CURRICULUM_BUCKET_REGION_CHECK_UNAVAILABLE",name,code(exc),flush=True)
        return False
    if STAGING_RE.search(name):
        return True
    try:
        tags = s3.get_bucket_tagging(Bucket=name, ExpectedBucketOwner=ACCOUNT)["TagSet"]
    except ClientError:
        return False
    return any(t["Key"].casefold() in {"environment","env","stage"} and t["Value"].casefold() in {"stage","staging"} for t in tags)


def classify(key):
    suffix=PurePosixPath(key).suffix.casefold()
    name=key.casefold()
    if suffix not in SUFFIXES or "fixture" in name or "canary" in name:
        return None
    if "@" in key or PERSONAL_PREFIX.search(ALLOWED_PERSONAL_WRAPPER.sub("library/",name)):
        return None
    if MEMO.search(name) and (ACADEMIC.search(name) or EXAM.search(name)):
        return "memos"
    if BOOK.search("/"+name) and (ACADEMIC.search(name) or suffix==".epub"):
        return "textbooks"
    if EXAM.search("/"+name) and ACADEMIC.search(name):
        return "previous_papers"
    return None


def main():
    assert os.environ.get("AWS_REGION")==REGION
    assert boto3.client("sts",region_name=REGION).get_caller_identity()["Account"]==ACCOUNT
    s3=boto3.client("s3",region_name=REGION)
    found=[b["Name"] for b in s3.list_buckets()["Buckets"] if stage_bucket(s3,b)]
    print("CURRICULUM_STOCKHOLM_STAGING_BUCKETS",json.dumps(sorted(found)),flush=True)
    assert found,"No eligible staging academic buckets found; not proof files are absent"
    total=collections.Counter()
    media=collections.Counter()
    year_counts=collections.defaultdict(collections.Counter)
    prefixes_checked=0
    blocked=[]
    unclassified=0
    for bucket in sorted(found):
        keys=set()
        scoped_prefixes=("",) if DEDICATED_RE.search(bucket) else PREFIXES
        rows=collections.Counter()
        for prefix in scoped_prefixes:
            try:
                for page in s3.get_paginator("list_objects_v2").paginate(
                    Bucket=bucket,Prefix=prefix,ExpectedBucketOwner=ACCOUNT,
                ):
                    for obj in page.get("Contents",[]):
                        key=obj["Key"]
                        if key in keys:
                            continue
                        keys.add(key)
                        if not obj["Size"] or obj["Size"]<=0:
                            continue
                        if ACADEMIC_META.fullmatch(PurePosixPath(key).name.casefold()):
                            rows["catalogue_metadata"]+=1
                        category=classify(key)
                        if not category:
                            if PurePosixPath(key).suffix.casefold() in SUFFIXES:
                                unclassified+=1
                            continue
                        rows[category]+=1
                        total[category]+=1
                        match=re.search(r"\b(20(?:1[5-9]|2[0-5]))\b",key)
                        if match:
                            year_counts[category][match.group(1)]+=1
                        if media[category]<3:
                            try:
                                blob=s3.get_object(Bucket=bucket,Key=key,Range="bytes=0-1023",ExpectedBucketOwner=ACCOUNT)
                                with blob["Body"] as contents:
                                    start=contents.read(1024)
                                expected=b"PK" if key.casefold().endswith(".epub") else b"%PDF-"
                                if start.startswith(expected):
                                    media[category]+=1
                            except ClientError as exc:
                                print("CURRICULUM_SAMPLE_READ_UNAVAILABLE",category,code(exc),flush=True)
                prefixes_checked+=1
            except ClientError as exc:
                blocked.append((bucket,prefix,code(exc)))
        print("CURRICULUM_BUCKET_COUNTS",bucket,json.dumps(dict(rows),sort_keys=True),flush=True)
    print("CURRICULUM_OBJECT_COUNTS",json.dumps({k:total[k] for k in ("textbooks","previous_papers","memos")}),flush=True)
    print("CURRICULUM_BINARY_SAMPLES",json.dumps(dict(media),sort_keys=True),flush=True)
    print("CURRICULUM_COUNTS_BY_YEAR",json.dumps({k:dict(v) for k,v in sorted(year_counts.items())},sort_keys=True),flush=True)
    print("CURRICULUM_COVERAGE",json.dumps({"prefixes_checked":prefixes_checked,"unclassified_pdf_epub":unclassified,"blocked":blocked}),flush=True)
    assert prefixes_checked,"No staging prefixes were readable; report access blocker, not absence"


if __name__=="__main__":
    main()
