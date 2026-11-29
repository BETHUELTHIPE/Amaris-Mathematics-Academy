"""Pin and reuse the Academy's verified blue-green and singleton deployment tools."""

import os
from pathlib import Path

BASE = "e6b9d3858039aff9f5d1ec78241218421724d1a2"
RELEASE = os.environ["BACKEND_SHA"]
FRONTEND = "sha256:ad7ca1d547290b8d3c3096769a781bc711a057915020a11d1a0b86596ceec5f7"
OLD_BASE = "164838a3143c22cc7b60ab669e1f0c7dca616a0f"
OLD_RELEASE = "8f7b34f436c0c1da6cc0bace9c62c89d0712c5d2"
OLD_FRONTEND = "sha256:6a90ef51552b39254b1945d8c3ff8ead5a8889da671122b7184558d56bb586c0"
BASE_WEB = "amaris-ecs-staging-alb-web:24"


def configure(file, *replacements):
    path = Path(file)
    code = path.read_text()
    for existing, replacement in replacements:
        assert existing in code, f"Missing reviewed release pin for {file}"
        code = code.replace(existing, replacement)
    if path.suffix == ".py":
        compile(code, str(path), "exec")
    path.write_text(code)


configure(
    "deploy/aws/paid-content/setup.py",
    (OLD_BASE, BASE),
    (OLD_RELEASE, RELEASE),
    ("amaris-ecs-staging-alb-web:17", BASE_WEB),
    ("amaris-ecs-staging-singleton-jobs:3", "amaris-ecs-staging-singleton-jobs:10"),
    (
        "def jobs():\n",
        '''def jobs():
    if os.environ.get("JOBS_ALREADY_RELEASED") == "true":
        assert service(JOBS)["taskDefinition"] == os.environ["JOBS_TASK"]
        print("The singleton already runs the verified tracing release.")
        return
''',
    ),
)
configure(
    "deploy/aws/paystack/staging-green-probe.py",
    (OLD_RELEASE, RELEASE),
    (OLD_FRONTEND, FRONTEND),
    ("amaris-ecs-staging-alb-web:17", BASE_WEB),
    (
        '  [[ "$root_status" == 200 && "$get_status" == 405 && "$post_status" == 403 ]]',
        '''  [[ "$root_status" == 200 && "$get_status" == 405 && "$post_status" == 403 ]]
  for route in student/library tutor/library; do
    code="$(request -o /dev/null -w '%{http_code}' "$origin/api/v1/$route/")"
    [[ "$code" == 401 || "$code" == 403 ]]
  done''',
    ),
)
configure(
    "deploy/aws/paystack/staging-native-rollout.py",
    (OLD_BASE, BASE),
    ("import json", "import json\nimport os"),
    (
        '    assert any(host["ec2InstanceId"] == spare and host["agentConnected"] for host in hosts)',
        '''    if spare == "existing":
        assert len(hosts) == 2 and all(host["agentConnected"] for host in hosts)
    else:
        assert any(host["ec2InstanceId"] == spare and host["agentConnected"] for host in hosts)''',
    ),
    ("placementConstraints=[],", 'placementConstraints=constraints if spare == "existing" else [],'),
    ("        placement_changed = True", '        placement_changed = spare != "existing"'),
    (
        'subprocess.run([sys.executable, "deploy/aws/paid-content/probe.py"], check=True)',
        '''verify = Path(os.environ["XRAY_RELEASE_DIR"]) / "ecs-verify.py"
        subprocess.run([sys.executable, str(verify), "private", *nodes], check=True)''',
    ),
)
configure(
    "deploy/aws/paystack/staging-green-probe.sh",
    (OLD_BASE, BASE),
    ("  python deploy/aws/paid-content/setup.py migrate\n", ""),
)
