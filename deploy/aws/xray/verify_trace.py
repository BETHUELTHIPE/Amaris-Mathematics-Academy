"""Verify a no-message invocation in both X-Ray and CloudWatch Logs."""

import base64
import json
import re
import time
from datetime import UTC, datetime

import boto3

REGION = "eu-north-1"
ACCOUNT = "110156539003"
FUNCTION = "amaris-file-storage-alerts"
LOG_GROUP = f"/aws/lambda/{FUNCTION}"
TRACE = re.compile(rb"XRAY TraceId:\s*(1-[a-f0-9]{8}-[a-f0-9]{24})")


def main():
    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account.")
    functions = session.client("lambda")
    status = functions.get_function_configuration(FunctionName=FUNCTION)
    if status["TracingConfig"]["Mode"] != "Active" or status["LastUpdateStatus"] != "Successful":
        raise RuntimeError("Lambda active tracing is not ready.")
    started = datetime.now(UTC)
    trace_id = None
    for attempt in range(5):
        result = functions.invoke(
            FunctionName=FUNCTION,
            InvocationType="RequestResponse",
            Payload=json.dumps({"Records": []}).encode(),
            LogType="Tail",
        )
        with result["Payload"] as stream:
            response = json.load(stream)
        if result.get("FunctionError") or response != {"batchItemFailures": []}:
            raise RuntimeError("The no-message trace test failed.")
        match = TRACE.search(base64.b64decode(result.get("LogResult", "")))
        if match:
            trace_id = match.group(1).decode()
            break
        time.sleep(2)

    xray = session.client("xray")
    logs = session.client("logs")
    function_arn = status["FunctionArn"]

    def is_function(trace):
        for segment in trace.get("Segments", []):
            document = json.loads(segment["Document"])
            resource = document.get("aws", {}).get("resource_arn", "").removesuffix(":$LATEST")
            if resource == function_arn or document.get("name") == FUNCTION:
                return True
        return False

    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if trace_id:
            traces = xray.batch_get_traces(TraceIds=[trace_id])["Traces"]
            search_from = int(started.timestamp() * 1000)
            matched = logs.filter_log_events(
                logGroupName=LOG_GROUP, startTime=search_from, filterPattern=f'"{trace_id}"',
            )["events"]
            if any(is_function(trace) for trace in traces) and matched:
                print(f"PASS matching X-Ray and CloudWatch Logs trace: {trace_id}.")
                return
        time.sleep(8)
    raise RuntimeError("Could not correlate a sampled Lambda invocation with an X-Ray trace and CloudWatch log.")


if __name__ == "__main__":
    main()
