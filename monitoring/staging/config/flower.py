"""Run only the native Flower observer against the existing staging DB14."""

import base64
import ipaddress
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit


def run():
    bind = ipaddress.IPv4Address(os.environ["AMARIS_FLOWER_BIND"])
    assert bind.is_private and not bind.is_loopback and not bind.is_link_local
    raw = os.environ["CELERY_BROKER_URL"]
    b = urlsplit(raw)
    assert b.scheme == "rediss" and b.path == "/14" and b.hostname and b.password
    options = dict(parse_qsl(b.query))
    assert options.get("ssl_cert_reqs") in {"required", "CERT_REQUIRED"}
    pem = os.environ["AMARIS_SHARED_VALKEY_CA"]
    if "-----BEGIN CERTIFICATE-----" not in pem:
        pem = base64.b64decode(pem, validate=True).decode()
    assert ":" in os.environ["FLOWER_BASIC_AUTH"]
    with tempfile.TemporaryDirectory(prefix="amaris-flower") as d:
        ca = Path(d) / "ca.pem"
        ca.write_text(pem)
        ca.chmod(0o600)
        options["ssl_ca_certs"] = str(ca)
        options["ssl_check_hostname"] = "true"
        url = urlunsplit(b._replace(query=urlencode(options)))
        import redis

        assert redis.Redis(
            host=b.hostname,
            port=b.port or 6379,
            password=unquote(b.password),
            ssl=True,
            ssl_ca_certs=str(ca),
            ssl_check_hostname=True,
            ssl_cert_reqs="required",
            socket_connect_timeout=4,
            socket_timeout=4,
        ).ping()
        (Path(d) / "observer.py").write_text(
            "import os\nfrom celery import Celery\napp=Celery('flower_observer',broker=os.environ['CELERY_BROKER_URL'])\n"
        )
        env = dict(
            os.environ,
            PYTHONPATH=d,
            FLOWER_ADDRESS=str(bind),
            FLOWER_PORT="5555",
            FLOWER_URL_PREFIX="admin/monitoring/flower",
            FLOWER_ENABLE_EVENTS="False",
            FLOWER_INSPECT_TIMEOUT="5000",
            FLOWER_PURGE_OFFLINE_WORKERS="86400",
            # About three hours of jobs. The default, 100,000, outgrows the container's memory in
            # 15 hours and stops all four tools. "Task history" keeps every job in a database.
            FLOWER_MAX_TASKS="5000",
            CELERY_BROKER_URL=url,
            CELERY_RESULT_BACKEND=url,
            SSL_CERT_FILE=str(ca),
        )
        env.pop("AMARIS_SHARED_VALKEY_CA", None)
        # Only the observer, no worker, beat or publisher is started.
        # Django's proxy only reads from it, with its own login, and is
        # the only source security group allowed to reach this listener.
        subprocess.run(["celery", "-A", "observer:app", "flower"], env=env, check=True)


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print("Staging Flower observer failed:", type(error).__name__, flush=True)
        raise SystemExit(1) from None
