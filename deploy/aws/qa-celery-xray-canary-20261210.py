"""Run actual application Beat and worker against a disposable broker and local X-Ray sink."""
import json
import os
import sys


def check(beat_file, worker_file):
    def segments(path):
        with open(path, encoding="utf-8") as source:
            return [json.loads(line.split("QA_XRAY_SEGMENT ",1)[1]) for line in source
                    if "QA_XRAY_SEGMENT " in line]

    beat, worker = segments(beat_file), segments(worker_file)
    producer = {x["trace_id"] for x in beat if x["name"] == "amaris-beat-staging"}
    consumer = {x["trace_id"] for x in worker if x["name"] == "amaris-celery-staging"}
    print(f"Fixture capture: {len(beat)} Beat segments, {len(worker)} worker segments; "
          f"{len(producer)} Beat service traces, {len(consumer)} worker service traces, "
          f"{len(producer & consumer)} shared traces.")
    if not producer or not consumer or not (producer & consumer):
        raise SystemExit("FAIL: release did not export one correlated Beat and worker trace in isolation.")
    with open(worker_file, encoding="utf-8") as source:
        assert any("amaris.telemetry.canary" in line and "succeeded" in line for line in source)
    print("PASS: real Beat publish -> isolated Valkey -> worker canary -> correlated sanitized X-Ray envelope.")


def main(role):
    from amaris_cms import xray_exporter

    class CaptureOnly:
        def put_trace_segments(self, TraceSegmentDocuments):
            for raw in TraceSegmentDocuments:
                doc = json.loads(raw)
                assert doc["annotations"]["environment"] == "staging"
                assert not ({"metadata", "user", "request", "response"} & doc.keys())
                print("QA_XRAY_SEGMENT " + json.dumps({
                    "name": doc["name"], "trace_id": doc["trace_id"],
                    "id": doc["id"], "parent_id": doc.get("parent_id")
                }), flush=True)
            return {"UnprocessedTraceSegments": []}

    shipped_cls = xray_exporter.XRaySpanExporter
    xray_exporter.XRaySpanExporter = lambda: shipped_cls(client=CaptureOnly())
    from django.conf import settings
    import django
    os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
    only_canary = {
        "qa-trace-emission": {
            "task":"amaris.telemetry.canary",
            "schedule":2.0,
            "options":{"queue":"trace-qa","expires":10},
        },
    }
    settings.CELERY_BEAT_SCHEDULE = only_canary
    django.setup()
    from amaris_cms.celery import app

    assert app.conf.broker_url == "redis://trace-qa-kv:6379/0", "Only use disposable Valkey"
    app.conf.task_default_queue = "trace-qa"
    app.conf.beat_schedule = only_canary
    assert set(app.conf.beat_schedule) == {"qa-trace-emission"}, "only synthetic task may be scheduled"
    if role == "beat":
        app.Beat(schedule="/tmp/qa-beat", max_interval=1, loglevel="INFO").run()
    elif role == "worker":
        app.start(["worker", "--loglevel=INFO", "-Q", "trace-qa", "--pool=solo",
                   "--without-gossip","--without-mingle","--without-heartbeat"])
    else:
        raise ValueError("Unknown fixture role")


if __name__ == "__main__":
    if sys.argv[1] == "check":
        check(*sys.argv[2:])
    else:
        main(sys.argv[1])
