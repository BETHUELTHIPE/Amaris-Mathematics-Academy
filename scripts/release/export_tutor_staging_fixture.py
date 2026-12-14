"""Read only the exact fixture workbook from the successful Stockholm report canary."""
import argparse
import base64
import csv
import hashlib
import json
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

ACCOUNT = "110156539003"
REGION = "eu-north-1"
BUCKET = f"amaris-staging-school-uploads-{ACCOUNT}-{REGION}"
PREFIX = "school-uploads/schools/REPORT-CANARY/"
START = datetime.fromisoformat("2026-12-14T12:02:40+00:00")
END = datetime.fromisoformat("2026-12-14T12:03:19+00:00")
EVENTS = {"login", "logout", "lesson_created", "student_assigned", "session_booked", "session_cancelled", "hours_logged"}


def aws(*args):
    x = subprocess.run(["aws", "--region", REGION, "--no-cli-pager", "--output", "json", *args],
                       text=True, capture_output=True, check=False, timeout=40)
    if x.returncode:
        reason = "AccessDenied" if "AccessDenied" in x.stderr else "AWS read failed"
        raise RuntimeError(f"{args[0]} {args[1]}: {reason}")
    return json.loads(x.stdout)


def run(cert):
    assert aws("sts", "get-caller-identity")["Account"] == ACCOUNT
    versions = aws("s3api", "list-objects-v2", "--bucket", BUCKET, "--prefix", PREFIX,
                   "--expected-bucket-owner", ACCOUNT).get("Contents", [])
    matched = [
        obj for obj in versions
        if START <= datetime.fromisoformat(obj["LastModified"].replace("Z", "+00:00")) < END
        and re.fullmatch(re.escape(PREFIX) + r"[0-9a-f]{32}/reports/2026-12-11/tutors_activity\.xlsx", obj["Key"])
    ]
    (item,) = matched
    assert 0 < item["Size"] <= 100_000
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        signed = aws("s3api", "get-object", "--bucket", BUCKET, "--key", item["Key"],
                     "--expected-bucket-owner", ACCOUNT, str(root / "fixture.xlsx"))
        assert signed.get("VersionId") not in (None, "", "null")
        assert signed["ServerSideEncryption"] == "aws:kms"
        assert signed["ContentLength"] == item["Size"]
        workbook = load_workbook(root / "fixture.xlsx", read_only=True, data_only=True)
        try:
            assert workbook.sheetnames == ["Tutor activity"]
            header, *rows = list(workbook.active.values)
            assert header == ("Name", "Tutor ID", "Students affected", "Event type", "Object",
                              "Timestamp (SAST)", "Duration (seconds)", "Score", "Result")
            assert len(rows) == len(EVENTS) and {row[3] for row in rows} == EVENTS
            for row in rows:
                assert row[0].startswith("Test tutor ")
                assert not any(isinstance(value, str) and value.startswith(("=", "+", "-", "@")) for value in row)
        finally:
            workbook.close()
        csv_file = root / "tutor-activities-staging.csv"
        with csv_file.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(header)
            writer.writerows(rows)
        envelope = root / "tutor-activities.encrypted"
        subprocess.run(["openssl", "cms", "-encrypt", "-aes-256-cbc", "-binary", "-in", str(csv_file), "-outform",
                        "DER", "-out", str(envelope), str(cert)], check=True)
        print(f"TUTOR_STAGING_CSV_ROWS={len(rows)} SHA256={hashlib.sha256(csv_file.read_bytes()).hexdigest()}")
        print("TUTOR_STAGING_CSV_ENVELOPE=" + base64.b64encode(envelope.read_bytes()).decode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("certificate", type=Path)
    run(parser.parse_args().certificate)
