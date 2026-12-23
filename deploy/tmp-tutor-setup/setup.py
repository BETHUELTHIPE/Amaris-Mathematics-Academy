"""TEMPORARY: put the approved Grade 10 extracts, the Claude key and one clean-up rule in place on staging.

Adds only. Refuses to replace anything different that is already there. The Tutor stays off. Prints no names or values.
"""
import hashlib
import json
import os
import sys

import boto3
from botocore.exceptions import ClientError

sys.path[:0] = ["scripts", "backend"]
from content.math_required_curriculum import required_context
from resolve_staging_curriculum_bucket import STUDENT_PARAM, parameter, resolve

R, ACCOUNT = "eu-north-1", "110156539003"
s3, ssm, ecs, iam, sm = (boto3.client(n, region_name=R) for n in ("s3", "ssm", "ecs", "iam", "secretsmanager"))
SCOPE = "caps/grade-10/mathematics/en"
PREFIX = f"curriculum/v1/{SCOPE}/"
TOPIC = "factorising-quadratic-trinomials"
DBE = ("Published by the Department of Basic Education, South Africa. No open licence. Short quotation, "
       "approved by the academy's owner on 2026-12-23 for the staging test.")
SIYAVULA = "Siyavula, CC BY 3.0 (https://creativecommons.org/licenses/by/3.0/). Approved by the academy's owner on 2026-12-23."
EXTRACTS = [
    ("caps-g10-algebraic-expressions", "policy", "CAPS Mathematics Grades 10-12", "Printed page 13, Algebra, Grade 10 column", DBE,
     "Manipulate algebraic expressions by: multiplying a binomial by a trinomial; factorising trinomials; factorising the "
     "difference and sums of two cubes; factorising by grouping in pairs; and simplifying, adding and subtracting algebraic "
     "fractions with denominators of cubes (limited to sum and difference of cubes)."),
    ("atp-2023-24-g10-term-1-factorisation", "policy", "2023/24 Annual Teaching Plan, Mathematics Grade 10",
     "Term 1, Algebraic expressions, item 5", DBE,
     "Factorisation to include types taught in Grade 9 and: Trinomials; Grouping in pairs; Sum and difference of two cubes."),
    ("siyavula-g10-trinomial-method", "textbook", "Siyavula Mathematics Grade 10 (learner, English)", "Section 1.7", SIYAVULA,
     "General procedure for factorising a trinomial.\n"
     "1. Take out any common factor in the coefficients of the terms of the expression to obtain an expression of the form "
     "ax² + bx + c where a, b and c have no common factors and a is positive.\n"
     "2. Write down two brackets with an x in each bracket and space for the remaining terms: (x  )(x  ).\n"
     "3. Write down a set of factors for a and c.\n"
     "4. Write down a set of options for the possible factors for the quadratic using the factors of a and c.\n"
     "5. Expand all options to see which one gives you the correct middle term bx.\n"
     "If c is positive, then the factors of c must be either both positive or both negative. If c is negative, it means only "
     "one of the factors of c is negative, the other one being positive. Once you get an answer, always multiply out your "
     "brackets again just to make sure it really works."),
    ("siyavula-g10-worked-example-13", "textbook", "Siyavula Mathematics Grade 10 (learner, English)",
     "Section 1.7, worked example 13 (slightly shortened)", SIYAVULA,
     "Worked example 13. Factorise: 3x² + 2x − 1.\n"
     "Step 1: Check that the quadratic is in required form ax² + bx + c.\n"
     "Step 2: Write down a set of factors for a and c. The possible factors for a are: 1 and 3. The possible factors for c "
     "are: −1 and 1. There are two possible options. Option 1: (x − 1)(3x + 1) = 3x² − 2x − 1. "
     "Option 2: (x + 1)(3x − 1) = 3x² + 2x − 1.\n"
     "Step 3: Check that the solution is correct by multiplying the factors: "
     "(x + 1)(3x − 1) = 3x² − x + 3x − 1 = 3x² + 2x − 1.\n"
     "Step 4: Write the final answer: 3x² + 2x − 1 = (x + 1)(3x − 1)."),
]


def dump(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode()


def build():
    files, refs = {}, []
    for ident, kind, title, locator, rights, excerpt in EXTRACTS:
        fields = {"id": ident, "kind": kind, "title": title, "locator": locator, "rights": rights, "excerpt": excerpt,
                  "approved_for_ai": True}
        body = dump({"schema_version": 1, **fields})
        folder = "policy/" if kind == "policy" else f"topics/{TOPIC}/textbook/"
        key = f"{PREFIX}{folder}{ident}.json"
        files[key] = body
        refs.append({**fields, "sha256": hashlib.sha256(body).hexdigest(), "object_key": key})
    topic = {"id": TOPIC, "title": "Factorising quadratic trinomials",
             "aliases": ["Factorising trinomials", "Factorisation of trinomials", "Factorise quadratic trinomials"],
             "sequence": 1, "term": 1, "week": 2, "references": refs}
    files[PREFIX + "manifest.json"] = dump({"schema_version": 1, "scope": SCOPE, "academic_year": 2024, "topics": [topic]})
    return files


def put(bucket, key, body):
    try:
        found = s3.get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=ACCOUNT)["Body"].read()
        if found != body:
            raise SystemExit("A different file is already there: " + key.removeprefix(PREFIX))
        return "already there"
    except ClientError as x:
        if x.response["Error"]["Code"] != "NoSuchKey":
            raise
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json", ServerSideEncryption="AES256",
                  ExpectedBucketOwner=ACCOUNT, IfNoneMatch="*")
    return "saved"


def extracts():
    bucket, _ = resolve()
    files = build()
    for key, body in files.items():
        print("SETUP extract", key.removeprefix(PREFIX), put(bucket, key, body))
    digest = hashlib.sha256(files[PREFIX + "manifest.json"]).hexdigest()
    os.environ["AMARIS_MATH_CURRICULUM_BUCKET"] = bucket
    os.environ["AMARIS_MATH_CURRICULUM_MANIFEST_HASHES"] = json.dumps({SCOPE: digest})
    seen = required_context(s3, grade=10, subject="mathematics", language="en", topic="factorising quadratic trinomials")
    print("SETUP the Tutor's own reader accepts", len(seen["references"]), "extracts, release", digest)


def key():
    value, name = os.environ["CLAUDE_KEY"].strip(), "amaris/staging/math-tutor/anthropic-api-key"
    if not value:
        raise SystemExit("No key")
    try:
        arn = sm.describe_secret(SecretId=name)["ARN"]
        if sm.get_secret_value(SecretId=name)["SecretString"] != value:
            raise SystemExit("A different key is already saved in AWS")
        print("SETUP key already in AWS")
    except sm.exceptions.ResourceNotFoundException:
        arn = sm.create_secret(Name=name, SecretString=value, Description="Claude key for the AI Tutor on staging")["ARN"]
        print("SETUP key copied to AWS")
    service, = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"]
    task = ecs.describe_task_definition(taskDefinition=service["taskDefinition"])["taskDefinition"]
    role, policy = task["executionRoleArn"].rsplit("/", 1)[1], "AmarisStagingMathTutorClaudeKey"
    if policy not in iam.list_role_policies(RoleName=role)["PolicyNames"]:
        iam.put_role_policy(RoleName=role, PolicyName=policy, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": arn}]}))
    print("SETUP staging start-up role may read this one key")


def cleanup():
    bucket = parameter(ssm, STUDENT_PARAM)
    rule = {"ID": "math-tutor-unfinished-uploads", "Status": "Enabled", "Filter": {"Prefix": "students/math-tutor/"},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}
    try:
        rules = s3.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
    except ClientError as x:
        if x.response["Error"]["Code"] != "NoSuchLifecycleConfiguration":
            raise
        rules = []
    if rule["ID"] not in [r.get("ID") for r in rules]:
        s3.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": [*rules, rule]})
    print("SETUP clean-up rule in place, rules now", len(rules) + (rule["ID"] not in [r.get("ID") for r in rules]))


if __name__ == "__main__":
    extracts()
    key()
    cleanup()
