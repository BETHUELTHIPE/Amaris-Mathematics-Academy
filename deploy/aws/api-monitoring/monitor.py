"""Apply the private API telemetry configuration to a copy of an ECS task."""
from copy import deepcopy
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
ACCESS = "access_log /dev/stdout amaris_api if=$amaris_api_component;"
DISABLED = "access_log off;"
LOG_CONFIG = "/etc/nginx/conf.d/00-amaris-api-logs.conf"


def configure(task, group, region):
    candidate = deepcopy(task)
    containers = {container["name"]: container for container in candidate["containerDefinitions"]}
    proxy = containers["cms"]
    if proxy.get("entryPoint") != ["/bin/sh", "-ec"] or len(proxy.get("command", [])) != 1:
        raise ValueError("Unexpected Nginx task startup")
    command = proxy["command"][0]
    if LOG_CONFIG in command:
        if command.count(ACCESS) != 1:
            raise ValueError("Unexpected existing API telemetry configuration")
    else:
        if command.count(DISABLED) != 1 or "exec /docker-entrypoint.sh nginx" not in command:
            raise ValueError("Expected the pinned ECS gateway configuration")
        fragment = (ROOT / "nginx-api-logs.conf").read_text().rstrip()
        command = (
            f"cat > {LOG_CONFIG} <<'AMARIS_API_LOG_CONFIGURATION'\n"
            f"{fragment}\nAMARIS_API_LOG_CONFIGURATION\n"
            + command.replace(DISABLED, ACCESS)
        )
        proxy["command"] = [command]
    proxy["logConfiguration"] = {
        "logDriver": "awslogs",
        "options": {
            "awslogs-group": group,
            "awslogs-region": region,
            "awslogs-stream-prefix": "api",
            "mode": "non-blocking",
            "max-buffer-size": "4m",
        },
    }

    # The frontend's loopback Django calls must cross the monitored gateway too.
    frontend = containers["frontend"]
    for row in frontend.get("environment", []):
        if row["name"] == "CMS_API_URL":
            row["value"] = re.sub(r"^http://(?:127\.0\.0\.1|localhost):8000(?=/|$)",
                                  "http://127.0.0.1:8080", row["value"])
    return candidate
