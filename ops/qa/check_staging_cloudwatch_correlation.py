"""Read-only browser and API CloudWatch correlation gate after a staging rollout."""
import argparse
import http.client
import json
import re
import secrets
import ssl
import time

import boto3

HOST = "16.171.164.5"
GROUP = "/amaris/mathematics-academy/staging"
ID = re.compile(r"^AMR-[a-f0-9]{32}$")
EVENT = re.compile(r'\{[^{}\r\n]*"request_id"\s*:\s*"AMR-[a-f0-9]{32}"[^{}\r\n]*\}')


def request(path, expected):
    # Anonymous staging probes only. The IP uses a staging certificate.
    connection = http.client.HTTPSConnection(HOST, timeout=9, context=ssl._create_unverified_context())
    try:
        connection.request("GET", path, headers={"User-Agent": "Amaris-CloudWatch-post-rollout-QA"})
        response = connection.getresponse()
        response.read(2_000_000)
        ids = [v for k, v in response.getheaders() if k.lower() == "x-correlation-id"]
        if response.status not in expected or len(ids) != 1 or not ID.fullmatch(ids[0]):
            raise RuntimeError(f"Staging probe returned HTTP {response.status} without a valid single ingress ID")
        return ids[0]
    finally:
        connection.close()


def collected(logs, request_id, start):
    found = set()
    for page in logs.get_paginator("filter_log_events").paginate(
        logGroupName=GROUP,
        startTime=start,
        filterPattern=f'"{request_id}"',
        PaginationConfig={"MaxItems": 100},
    ):
        for item in page.get("events", []):
            message = item.get("message", "")
            payloads = [message]
            try:
                envelope = json.loads(message)
                if isinstance(envelope, dict):
                    payloads.extend(v for k, v in envelope.items() if k in ("log", "message") and isinstance(v, str))
            except json.JSONDecodeError:
                pass
            for text in (text for payload in payloads for text in EVENT.findall(payload)):
                try:
                    event = json.loads(text)
                except json.JSONDecodeError:
                    continue
                # Do not echo arbitrary log messages or any user data.
                if event.get("request_id") != request_id:
                    continue
                if event.get("event") in ("request.received", "request.complete"):
                    value = event.get("component")
                    if value in ("nginx", "frontend", "django"):
                        found.add(value)
                if event.get("event") == "xray_request":
                    found.add("sampled-xray")
    return found


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wait-seconds", type=int, default=120, choices=range(10, 181), metavar="10..180")
    args = p.parse_args()
    start = int(time.time() * 1000) - 1000
    # A unique absent course ensures a genuine frontend→Django cache miss.
    page_id = request("/courses/qa-correlation-" + secrets.token_hex(6), {404})
    api_id = request("/api/v1/student/orders/", {401, 403})
    if page_id == api_id:
        raise RuntimeError("Ingress re-used a request ID across different requests")
    logs = boto3.client("logs", region_name="eu-north-1")
    required = {page_id: {"nginx", "frontend", "django"}, api_id: {"nginx", "django"}}
    deadline = time.monotonic() + args.wait_seconds
    while True:
        found = {rid: collected(logs, rid, start) for rid in required}
        if all(parts <= found[rid] for rid, parts in required.items()):
            print(json.dumps({"status":"pass","request_components":{x:sorted(y) for x,y in found.items()}}))
            return
        if time.monotonic() >= deadline:
            print(json.dumps({"status":"fail","missing_components":{rid:sorted(parts-found[rid]) for rid,parts in required.items()}}))
            raise SystemExit(1)
        time.sleep(5)


if __name__ == "__main__":
    main()
