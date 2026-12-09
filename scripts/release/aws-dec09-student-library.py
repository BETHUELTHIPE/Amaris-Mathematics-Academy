"""Check actual authenticated Library download and object privacy on AWS staging."""
import json
import os
import runpy
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import Request
from uuid import uuid4

qa = runpy.run_path("scripts/release/aws-live-student-acceptance.py")
qa["fixture"].__globals__["FIXTURE"] = "scripts/release/aws-dec09-library-fixture.sh"

def main():
    request, need, fixture = (qa[key] for key in ("request", "need", "fixture"))
    run, api, auth = (qa[key] for key in ("RUN", "API", "AUTH"))
    expected = os.environ["EXPECTED_STAGING_SHA"]
    status, _, raw = request(qa["SITE"] + "/health/version/")
    assert status == 200, f"Staging version endpoint HTTP {status}"
    payload = json.loads(raw)
    assert payload.get("git_sha") == expected, "Staging release does not match the preapproved test pin"
    print("PASS: AWS staging release SHA matches the pinned artifact.", flush=True)
    assert qa["PUBLIC"] and os.environ["SUPABASE_ACCESS_TOKEN"]
    rows = need(request(f"https://api.supabase.com/v1/projects/{qa['PROJECT']}/api-keys?reveal=true",
                        headers={"Authorization": "Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}),
                200, "Staging key permission")
    key = next(row["api_key"] for row in rows if row.get("name") == "service_role" and row.get("api_key", "").startswith("eyJ"))
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    uid = str(uuid4())
    created = []
    fixture_started = False
    listing = api + "/student/library/?" + urlencode({"q": "AWS staging synthetic student Library " + run})
    download = api + "/student/library/" + uid + "/download/"
    try:
        student = qa["provision"](admin, "amaris-library-qa", created)
        fixture_started = True
        fixture("prepare", uid)
        assert need(request(listing, headers=student), 200, "Unpublished Library list")["count"] == 0
        assert request(download, headers=student)[0] == 404
        print("PASS: a verified student cannot list or download the unpublished worksheet.", flush=True)
        fixture("publish", uid)
        result = need(request(listing, headers=student), 200, "Published Library list")
        assert result["count"] == 1 and result["results"][0]["id"] == uid
        for endpoint in (listing, download):
            assert request(endpoint)[0] in (401, 403)
        print("PASS: verified student sees the published worksheet; anonymous list and download are denied.", flush=True)
        opener = qa["build_opener"](qa["NoRedirect"]())
        try:
            with opener.open(Request(download, headers=student), timeout=18) as response:
                raise AssertionError(f"Expected a signed download redirect, got {response.status}")
        except HTTPError as error:
            assert error.code in (302, 303, 307, 308), f"Library download returned HTTP {error.code}"
            assert "private" in error.headers.get("Cache-Control", "") and "no-store" in error.headers.get("Cache-Control", "")
            link = urlsplit(error.headers["Location"])
        host = link.hostname or ""
        assert link.scheme == "https" and (host == qa["PROJECT"] + ".supabase.co" or host.startswith(qa["PROJECT"] + ".storage.supabase."))
        fields = parse_qs(link.query)
        assert fields.get("X-Amz-Expires") == ["300"] and "X-Amz-Signature" in fields
        signed_status, _, body = request(link.geturl())
        assert signed_status == 200 and body == ("AWS staging synthetic worksheet " + run + "\n").encode()
        assert request(urlunsplit((link.scheme, link.netloc, link.path, "", "")))[0] in (401, 403, 404)
        print("PASS: five-minute signed staging storage download matches the uploaded bytes; unsigned storage is denied.", flush=True)
    finally:
        try:
            if fixture_started:
                fixture("cleanup", uid)
        finally:
            for id_ in created:
                assert request(auth + "/admin/users/" + id_, method="DELETE", headers=admin)[0] in (200, 204)
            if created:
                print("PASS: disposable verified staging Auth identity removed.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        safe = str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__
        print("Library acceptance stopped:", safe, flush=True)
        raise SystemExit(1) from None
