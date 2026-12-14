"""Read-only academic storage audit, restricted to Stockholm staging objects."""
import collections
import io
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
from pathlib import PurePosixPath

import boto3
from botocore.exceptions import ClientError
from pypdf import PdfReader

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
    "academic/", "exam-preparation/", "exam_prep/", "my-exam-preparation/", "exam_preparations/",
    "number-patterns/", "number_patterns/", "dbe/", "nsc/", "school-resources/", "library-content/",
    "paid-content/", "private/curriculum/", "private/library/", "ai-tutor/curriculum/",
    "knowledge_base/", "dbepastpapers/", "math-knowledge/", "public/education/",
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


def safe_document(key):
    name = key.casefold()
    return ("@" not in name and not PERSONAL_PREFIX.search(ALLOWED_PERSONAL_WRAPPER.sub("library/", name))
            and not re.search(r"(?:synthetic|fixture|canary|student[-_]?uploads?|profile)", name))


def inspect_object(s3, bucket, key, size, candidate, allow_pdf_body):
    if candidate is None and not allow_pdf_body:
        return None, False
    try:
        # Signature verification is a small byte-range read. Only narrowly scoped
        # academic PDFs too generic to classify are read for first-page signals.
        if candidate is None and allow_pdf_body and 8 <= size <= 5 * 1024 * 1024:
            blob = s3.get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=ACCOUNT)
            with blob["Body"] as stream:
                raw = stream.read(5 * 1024 * 1024 + 1)
            if len(raw) != size or not raw.startswith(b"%PDF-"):
                return None, False
            reader = PdfReader(io.BytesIO(raw), strict=False)
            if reader.is_encrypted:
                return None, False
            pages = [reader.pages[i].extract_text() or "" for i in range(min(2, len(reader.pages)))]
            body = re.sub(r"\s+", " ", " ".join(pages)).casefold()
            if re.search(r"mathematics|mathematical literacy|wiskunde",body):
                if re.search(r"marking guidelines|marking memorandum|nasienriglyne",body):
                    return "memos", True
                if re.search(r"national senior certificate|nasionale senior sertifikaat|school certificate",body):
                    if re.search(r"question paper|examination|vraestel|mathematics p[12]|wiskunde v[12]",body):
                        return "previous_papers", True
            return None, True
        if candidate is None:
            return None, False
        blob=s3.get_object(Bucket=bucket,Key=key,Range="bytes=0-1023",ExpectedBucketOwner=ACCOUNT)
        with blob["Body"] as stream:
            raw=stream.read(1024)
        expected=b"PK" if key.casefold().endswith(".epub") else b"%PDF-"
        return (candidate, True) if raw.startswith(expected) else (None, False)
    except Exception:
        # Suppress content, object paths, and parser errors from shared CI logs.
        return None, False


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
    top_academic=re.compile(r'textbook|curricul|academ|librar|knowledge|exam|paper|memo|marking|siyavula|number.pattern|nsc|caps|ncv|tvet|ieb|dbe',re.I)
    safe_direct=tuple(p for p in PREFIXES if top_academic.search(p))
    prefixes_checked=0
    blocked=[]
    unclassified=0
    for bucket in sorted(found):
        keys=set()
        discovered = ()
        try:
            root = s3.list_objects_v2(Bucket=bucket, Delimiter="/", MaxKeys=250, ExpectedBucketOwner=ACCOUNT)
            discovered = tuple(o["Prefix"] for o in root.get("CommonPrefixes", []) if top_academic.search(o["Prefix"])
                               and safe_document(o["Prefix"]))
        except ClientError:
            pass
        scoped_prefixes=("",) if DEDICATED_RE.search(bucket) else tuple(set(PREFIXES) | set(discovered))
        pending=[]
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
                        if PurePosixPath(key).suffix.casefold() not in SUFFIXES or not safe_document(key):
                            continue
                        candidate=classify(key)
                        safe_pdf_read=(key.casefold().endswith(".pdf") and
                                       any(key.casefold().startswith(p) for p in (*safe_direct,*discovered)))
                        pending.append((key,obj["Size"],candidate,safe_pdf_read))
                prefixes_checked+=1
            except ClientError as exc:
                blocked.append((bucket,prefix,code(exc)))
        # Keep the sample bounded for repository runner capacity and data minimization.
        assert len(pending)<=1500, "Stop: the staging scope exceeded the bounded inspection budget"
        with ThreadPoolExecutor(max_workers=10) as pool:
            checks=pool.map(lambda row: inspect_object(s3,bucket,*row),pending)
            for (key,_size,original_category,_safe), (category,signature) in zip(pending,checks):
                if category is None:
                    unclassified+=1
                    continue
                rows[category]+=1
                total[category]+=1
                if signature:
                    media[category]+=1
                match=re.search(r"(?<!\d)(20(?:1[5-9]|2[0-5]))(?!\d)",key)
                if match:
                    year_counts[category][match.group(1)]+=1
        print("CURRICULUM_BUCKET_COUNTS",bucket,json.dumps(dict(rows),sort_keys=True),flush=True)
    print("CURRICULUM_OBJECT_COUNTS",json.dumps({k:total[k] for k in ("textbooks","previous_papers","memos")}),flush=True)
    print("CURRICULUM_BINARY_SAMPLES",json.dumps(dict(media),sort_keys=True),flush=True)
    print("CURRICULUM_COUNTS_BY_YEAR",json.dumps({k:dict(v) for k,v in sorted(year_counts.items())},sort_keys=True),flush=True)
    print("CURRICULUM_COVERAGE",json.dumps({"prefixes_checked":prefixes_checked,"unclassified_pdf_epub":unclassified,"blocked":blocked}),flush=True)
    assert prefixes_checked,"No staging prefixes were readable; report access blocker, not absence"


if __name__=="__main__":
    main()
