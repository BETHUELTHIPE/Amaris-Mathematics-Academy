"""Translate the Academy's sanitized OpenTelemetry spans to AWS X-Ray."""

import json
import os
import re
from collections.abc import Sequence
from typing import Any

import boto3
from botocore.config import Config
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import SpanKind, StatusCode


def xray_trace_id(trace_id: int) -> str:
    formatted = f"{trace_id:032x}"
    return f"1-{formatted[:8]}-{formatted[8:]}"


def segment_document(span: ReadableSpan) -> dict[str, Any]:
    context = span.context
    if (
        context is None
        or not context.is_valid
        or span.start_time is None
        or span.end_time is None
    ):
        raise ValueError("AWS X-Ray needs a completed span with a valid trace context.")
    attrs = span.resource.attributes
    service, environment = attrs["service.name"], attrs["deployment.environment.name"]
    root = span.parent is None or span.kind in (SpanKind.SERVER, SpanKind.CONSUMER)
    segment: dict[str, Any] = {
        "name": f"{service}-{environment}" if root else span.name,
        "id": f"{context.span_id:016x}",
        "trace_id": xray_trace_id(context.trace_id),
        "start_time": span.start_time / 1_000_000_000,
        "end_time": span.end_time / 1_000_000_000,
        "annotations": {"environment": environment, "operation": span.name},
    }
    if span.parent is not None:
        segment["parent_id"] = f"{span.parent.span_id:016x}"
    if not root:
        segment["type"] = "subsegment"
    if root and "service.version" in attrs:
        segment["service"] = {"version": attrs["service.version"]}

    values = span.attributes or {}
    method = values.get("http.request.method")
    code = values.get("http.response.status_code")
    if method or code:
        http: dict[str, Any] = {}
        if method:
            http["request"] = {"method": method}
        if code:
            http["response"] = {"status": code}
        segment["http"] = http
    if code == 429:
        segment["throttle"] = True
    if isinstance(code, int) and 400 <= code < 500:
        segment["error"] = True
    elif span.status.status_code == StatusCode.ERROR or (
        isinstance(code, int) and code >= 500
    ):
        segment["fault"] = True
    return segment


class XRaySpanExporter(SpanExporter):
    """Send through the AWS SDK using the runtime IAM credential chain."""

    def __init__(self, client: Any = None):
        if client is None:
            region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION", "")
            if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d", region):
                raise ValueError("Configure the AWS Region for trace export.")
            client = boto3.client(
                "xray",
                region_name=region,
                config=Config(
                    connect_timeout=1,
                    read_timeout=2,
                    retries={"total_max_attempts": 2},
                    ignore_configured_endpoint_urls=True,
                ),
            )
        self.client = client

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        documents = [
            json.dumps(segment_document(span), separators=(",", ":")) for span in spans
        ]
        processed = True
        for start in range(0, len(documents), 50):
            response = self.client.put_trace_segments(
                TraceSegmentDocuments=documents[start : start + 50]
            )
            if response.get("UnprocessedTraceSegments"):
                processed = False
        return SpanExportResult.SUCCESS if processed else SpanExportResult.FAILURE
