"""Private archive adapter for the Airflow command. This never dispatches email."""

from hashlib import sha256
import json


PREFIX = "students/math-tutor/reports/v1/"


def store_once(client, bucket, snapshot):
    """Atomically archive the first report for a learner/window.

    Return False after a safe retry that hits an existing key. S3 409 and other
    unexpected errors bubble up. IAM must forbid deletes/overwrites and block all
    public access. Admin/recipient access must go through an authenticated app.
    """
    subject = snapshot["learner_id"]
    window_start = snapshot["start"]
    kind = snapshot["kind"]
    snapshot_key = sha256(f"{kind}|{window_start}|{subject}".encode("utf-8")).hexdigest()
    key = f"{PREFIX}{kind}/{window_start[:10]}/{snapshot_key}.json"
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > 256 * 1024:
        raise ValueError("Report exceeds maximum archive size.")
    try:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=payload,
            ContentType="application/json",
            CacheControl="private, no-store",
            IfNoneMatch="*",
            ServerSideEncryption="AES256",
        )
    except Exception as exc:
        if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") == 412:
            return False
        raise
    return True
