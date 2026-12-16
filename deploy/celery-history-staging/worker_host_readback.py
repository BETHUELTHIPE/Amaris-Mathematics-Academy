import re
import subprocess
import sys

runtime = sys.argv[1]
assert re.fullmatch("[a-f0-9]{64}", runtime)
live = subprocess.run(["docker", "top", runtime, "-eo", "args"], capture_output=True, text=True)
print("WORKER_PROCESS_READ", live.returncode, len(live.stdout.splitlines()))
for line in live.stdout.splitlines():
    if "celery" in line.lower():
        print("WORKER_PROCESS", "worker" in line, "beat" in line or " -B" in line)
logs = subprocess.run(["docker", "logs", "--since", "15m", runtime], capture_output=True, text=True)
lines = (logs.stdout + "\n" + logs.stderr).splitlines()
print("WORKER_LOG_READ", logs.returncode, len(lines))
for key, term in {
    "beat_start": "beat: starting", "beat_due": "scheduler: sending due task",
    "received": " received", "succeeded": " succeeded", "signal_error": "signal handler",
    "ledger_write_error": "could not persist celery task history", "permission": "permission denied",
    "schedule_error": "schedule file", "module_import": "modulenotfounderror",
}.items():
    print("WORKER_LOG_COUNT", key, sum(term in line.lower() for line in lines))
for line in lines:
    queue = re.search(r"(?:\.>\s*|queue=)(default|notifications|critical|school_uploads)(?:\s|$)", line)
    if queue:
        print("WORKER_DECLARED_QUEUE", queue[1])
    if "scheduler: sending due task" in line.lower():
        match = re.search(r"\(([A-Za-z0-9_.]+)\)", line)
        if match:
            print("WORKER_BEAT_TASK", match[1])
