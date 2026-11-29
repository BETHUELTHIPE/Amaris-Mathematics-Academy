#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ ]]
worker="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1" --filter label=com.amazonaws.ecs.container-name=celery-worker)"
[[ "$worker" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$worker" python - <<'PY'
import os
from pathlib import Path

try:
    for entry in Path("/proc/1/environ").read_bytes().split(b"\0"):
        if entry:
            name, _, value = os.fsdecode(entry).partition("=")
            os.environ[name] = value
    assert os.environ["OTEL_DEPLOYMENT_ENVIRONMENT"] == "staging"
    assert os.environ["AMARIS_OTEL_DESTINATION"] == "xray"
    os.environ["AMARIS_OTEL_SAMPLE_RATIO"] = "1"
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
    from amaris_cms.telemetry import flush_traces, initialize_tracing
    assert initialize_tracing("canary")
    import django
    django.setup()
    from django.conf import settings
    from opentelemetry import trace
    from amaris_cms.celery import app
    from amaris_cms.xray_exporter import xray_trace_id
    assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
    with trace.get_tracer("amaris.canary").start_as_current_span("telemetry.canary") as span:
        app.tasks["amaris.telemetry.canary"].apply_async(queue="default", expires=60, retry=False)
        trace_id = xray_trace_id(span.get_span_context().trace_id)
    assert flush_traces()
    print(trace_id)
except Exception as error:
    raise SystemExit(f"Worker canary could not start: {type(error).__name__}") from None
PY
