import atexit
import os
import shutil
import tempfile

if "PROMETHEUS_MULTIPROC_DIR" not in os.environ:
    # Each worker counts its own requests. This folder adds the workers up, so monitoring does not see
    # a different worker's numbers at every check. It must be set before Django is imported.
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = tempfile.mkdtemp(prefix="amaris-metrics-")
    _owner = os.getpid()
    atexit.register(
        lambda: os.getpid() == _owner and shutil.rmtree(os.environ["PROMETHEUS_MULTIPROC_DIR"], ignore_errors=True)
    )

# Share database connections between requests. Set before Django is imported, and only for the web
# server: background jobs start copies of themselves, which must not share one connection.
os.environ.setdefault("DATABASE_POOL", "true")


def env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


bind = os.getenv("GUNICORN_BIND", "0.0.0.0:8000")
worker_class = "amaris_cms.workers.PrivacyUvicornWorker"
workers = env_int("WEB_CONCURRENCY", 3)
timeout = env_int("GUNICORN_TIMEOUT", 60)
graceful_timeout = env_int("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = env_int("GUNICORN_KEEPALIVE", 5)
# A worker starts afresh after this many requests, in case it slowly takes up more memory. Starting takes
# several seconds of a whole processor, and 100 busy students send 1,000 requests in a few seconds.
max_requests = env_int("GUNICORN_MAX_REQUESTS", 50000)
max_requests_jitter = env_int("GUNICORN_MAX_REQUESTS_JITTER", 10000)
worker_tmp_dir = "/dev/shm"
accesslog = "-"
# Privacy-preserving access log: omit client IP, query strings, referrer and user-agent.
access_log_format = '%(t)s "%(m)s %(U)s" %(s)s %(b)s %(L)s'
errorlog = "-"
capture_output = True


def when_ready(server):
    # Opt-in only: never start a second scheduler in Gunicorn request workers.
    # Production runs one web instance; no new service is provisioned.
    from amaris_cms.colocated_notifications import start_notifications

    start_notifications(server.log)


def child_exit(server, worker):
    from prometheus_client import multiprocess

    multiprocess.mark_process_dead(worker.pid)


def on_exit(server):
    from amaris_cms.colocated_notifications import stop_notifications

    stop_notifications(server.log)
