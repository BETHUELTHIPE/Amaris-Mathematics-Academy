"""Connect only to the authorized staging ALB through the existing SSM node."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler

from aws_ecs_discovery import aws, ACCOUNT

NODE = "i-02855f007d15af597"
HOST = "amaris-staging-alb-1489821288.eu-north-1.elb.amazonaws.com"
PORT = 4310
BASE = f"http://127.0.0.1:{PORT}"

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("probe", "browser", "performance", "student"))
    args = parser.parse_args()
    transport = os.environ.get("QA_TRANSPORT")
    source = "http://" + HOST
    remote_host, remote_port = HOST, 80
    target_source = "public-alb"
    if transport not in {"direct", "ssm"}:
        raise RuntimeError("No verified staging transport was selected.")
    process = None
    reader = None
    state = {"session": None, "error": None, "port_opened": False, "remote_connection_failed": False}
    def collect():
        # Keep session output out of logs/artifacts: tokens must never be disclosed.
        for line in process.stdout:
            if "Port " in line and "opened" in line:
                state["port_opened"] = True
            if "Connection to destination port failed" in line or "Unable to connect to destination" in line:
                state["remote_connection_failed"] = True
            match = re.search(r"Starting session with SessionId:\s*([A-Za-z0-9_.:@-]+)", line)
            if match:
                state["session"] = match.group(1)
            match = re.search(r"An error occurred \(([A-Za-z0-9]+)\)", line)
            if match:
                state["error"] = match.group(1)
    try:
        if transport == "ssm":
            if aws("sts", "get-caller-identity", "--query", "Account") != ACCOUNT:
                raise RuntimeError("AWS account mismatch; no connection was opened.")
            # The node cannot reach the ALB's IPv6 listener. Resolve one healthy,
            # private frontend target belonging to the authorized active ECS service.
            services = aws("ecs", "describe-services", "--cluster",
                           "arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging",
                           "--services", "amaris-web-staging-stateless")
            targets = []
            target_report = []
            for service in services.get("services", []):
                if service.get("serviceName") != "amaris-web-staging-stateless" or service.get("runningCount", 0) < 1:
                    continue
                for balance in service.get("loadBalancers", []):
                    group = balance.get("targetGroupArn")
                    if not group:
                        continue
                    metadata = aws("elbv2", "describe-target-groups", "--target-group-arns", group)
                    frontend_groups = set()
                    for definition in metadata.get("TargetGroups", []):
                        for arn in definition.get("LoadBalancerArns", []):
                            balancers = aws("elbv2", "describe-load-balancers", "--load-balancer-arns", arn)
                            if not any(item.get("DNSName") == HOST for item in balancers.get("LoadBalancers", [])):
                                continue
                            listeners = aws("elbv2", "describe-listeners", "--load-balancer-arn", arn)
                            for listener in listeners.get("Listeners", []):
                                if listener.get("Port") != 80 or listener.get("Protocol") != "HTTP":
                                    continue
                                for action in listener.get("DefaultActions", []):
                                    if action.get("TargetGroupArn"):
                                        frontend_groups.add(action["TargetGroupArn"])
                                    frontend_groups.update(item["TargetGroupArn"] for item in action.get("ForwardConfig", {}).get("TargetGroups", []))
                    print("AMARIS_SSM_SERVICE_MAPPING=" + json.dumps({
                        "container": balance.get("containerName"), "container_port": balance.get("containerPort"),
                        "listener_80_target": group in frontend_groups,
                    }), flush=True)
                    if group not in frontend_groups:
                        continue
                    target_type = next((item.get("TargetType") for item in metadata.get("TargetGroups", [])), None)
                    health = aws("elbv2", "describe-target-health", "--target-group-arn", group)
                    for item in health.get("TargetHealthDescriptions", []):
                        target = item.get("Target", {})
                        target_report.append({"type": target_type, "id": target.get("Id"), "port": target.get("Port"),
                                              "health": item.get("TargetHealth", {}).get("State")})
                        if item.get("TargetHealth", {}).get("State") != "healthy":
                            continue
                        host = target.get("Id", "")
                        if target_type == "instance" and re.fullmatch(r"i-[0-9a-f]+", host):
                            instances = aws("ec2", "describe-instances", "--instance-ids", host,
                                            "--query", "Reservations[].Instances[].PrivateIpAddress")
                            host = next(iter(instances), "")
                        try:
                            address = ipaddress.ip_address(host)
                        except ValueError:
                            continue
                        if address.version == 4 and address.is_private and 1 <= target.get("Port", 0) <= 65535:
                            targets.append((str(address), target["Port"]))
            print("AMARIS_SSM_TARGETS=" + json.dumps(target_report[:10]), flush=True)
            target_source = "registered-alb-target"
            if not targets:
                # A healthy ECS container does not imply registration in the ALB.
                # Inspect only this service's running task network metadata.
                target_source = "running-ecs-frontend:3000; ALB target registration remains unverified"
                listed = aws("ecs", "list-tasks", "--cluster",
                             "arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging",
                             "--service-name", "amaris-web-staging-stateless", "--desired-status", "RUNNING")
                arns = listed.get("taskArns", [])
                if arns:
                    tasks = aws("ecs", "describe-tasks", "--cluster",
                                "arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging",
                                "--tasks", *arns[:10])
                    for task in tasks.get("tasks", []):
                        if task.get("lastStatus") != "RUNNING":
                            continue
                        for container in task.get("containers", []):
                            if container.get("name") != "cms" or container.get("lastStatus") != "RUNNING":
                                continue
                            for interface in container.get("networkInterfaces", []):
                                value = interface.get("privateIpv4Address", "")
                                try:
                                    address = ipaddress.ip_address(value)
                                except ValueError:
                                    continue
                                if address.version == 4 and address.is_private:
                                    frontend_running = any(item.get("name") == "frontend" and item.get("lastStatus") == "RUNNING" for item in task.get("containers", []))
                                    targets.append((str(address), 3000 if frontend_running else 8080))
                            if targets:
                                continue
                            # Bridge tasks expose a dynamic hostPort on their ECS node.
                            bindings = [item for item in container.get("networkBindings", [])
                                        if item.get("containerPort") == 8080 and item.get("protocol", "tcp") == "tcp"]
                            parent = task.get("containerInstanceArn")
                            if parent and bindings:
                                nodes = aws("ecs", "describe-container-instances", "--cluster",
                                            "arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging",
                                            "--container-instances", parent,
                                            "--query", "containerInstances[].ec2InstanceId")
                                for node in nodes:
                                    addresses = aws("ec2", "describe-instances", "--instance-ids", node,
                                                    "--query", "Reservations[].Instances[].PrivateIpAddress")
                                    for value in addresses:
                                        address = ipaddress.ip_address(value)
                                        if address.version == 4 and address.is_private:
                                            targets.extend((str(address), item["hostPort"]) for item in bindings
                                                           if 1 <= item.get("hostPort", 0) <= 65535)
                print("AMARIS_SSM_TASK_TARGETS=" + json.dumps({"source": target_source, "targets": targets}), flush=True)
            if not targets:
                raise RuntimeError("No reachable candidate from the active ECS frontend task metadata; no tunnel was opened.")
            remote_host, remote_port = sorted(set(targets))[0]
            parameters = {"host": [remote_host], "portNumber": [str(remote_port)], "localPortNumber": [str(PORT)]}
            process = subprocess.Popen(
                ["aws", "ssm", "start-session", "--region", "eu-north-1",
                 "--target", NODE, "--document-name", "AWS-StartPortForwardingSessionToRemoteHost",
                 "--parameters", json.dumps(parameters),
                 "--reason", "Read-only Amaris staging student browser QA"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                start_new_session=True,
            )
            reader = threading.Thread(target=collect, daemon=True)
            reader.start()
            base = BASE
        else:
            base = os.environ["AWS_STUDENT_BASE_URL"].rstrip("/")
            if base != source and not base.startswith("https://"):
                raise RuntimeError("Unexpected staging endpoint.")
        opener = build_opener(NoRedirect)
        ready = False
        last = "NO_HTTP_RESPONSE"
        for _ in range(30):
            if process is not None and process.poll() is not None:
                raise RuntimeError("SSM connection failed (" + (state["error"] or "PLUGIN_EXIT") + ").")
            try:
                with opener.open(base + "/", timeout=3) as response:
                    ready = response.status == 200 and "text/html" in response.headers.get("Content-Type", "")
                    last = "HTTP_" + str(response.status)
                    if ready:
                        break
            except HTTPError as error:
                last = "HTTP_" + str(error.code)
            except (URLError, OSError, TimeoutError) as error:
                reason = getattr(error, "reason", error)
                last = "NETWORK_" + type(reason).__name__ + "_" + str(getattr(reason, "errno", ""))

            time.sleep(1)
        report = {
            "transport": transport, "source": source, "browser_base_url": base,
            "ssm_remote_host": remote_host, "ssm_remote_port": remote_port,
            "load_balancer_bypassed": transport == "ssm", "target_source": target_source,
            "status": "PASS" if ready else "BLOCKED", "probe": last,
            "session_started": bool(state["session"]), "local_port_opened": state["port_opened"],
            "remote_connection_failed": state["remote_connection_failed"],
            "scope": "existing-node port forwarding only; no remote shell commands or infrastructure changes",
            "performance_limit": "SSM transport lab timings do not establish public Internet performance",
        }
        output = Path("artifacts/aws-staging/connection.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + "\n")
        print("AMARIS_SSM_CONNECTION=" + json.dumps(report), flush=True)
        if not ready and transport == "ssm":
            try:
                node = aws("ec2", "describe-instances", "--instance-ids", NODE,
                           "--query", "Reservations[].Instances[].{vpc:VpcId,subnet:SubnetId,groups:SecurityGroups[].GroupId}")
                interfaces = aws("ec2", "describe-network-interfaces", "--filters",
                                 "Name=addresses.private-ip-address,Values=" + remote_host,
                                 "--query", "NetworkInterfaces[].{vpc:VpcId,subnet:SubnetId,groups:Groups[].GroupId}")
                group_ids = sorted({group for item in node + interfaces for group in item.get("groups", [])})
                permissions = aws("ec2", "describe-security-groups", "--group-ids", *group_ids,
                                  "--query", "SecurityGroups[].{id:GroupId,inbound:IpPermissions[].{protocol:IpProtocol,from:FromPort,to:ToPort,ipv4:IpRanges[].CidrIp,ipv6:Ipv6Ranges[].CidrIpv6,groups:UserIdGroupPairs[].GroupId},outbound:IpPermissionsEgress[].{protocol:IpProtocol,from:FromPort,to:ToPort,ipv4:IpRanges[].CidrIp,ipv6:Ipv6Ranges[].CidrIpv6,groups:UserIdGroupPairs[].GroupId}}") if group_ids else []
                print("AMARIS_SSM_NETWORK=" + json.dumps({"node": node, "task_interfaces": interfaces, "permissions": permissions}), flush=True)
            except RuntimeError as error:
                print("Network metadata unavailable: " + str(error), file=sys.stderr)
        if not ready:
            raise RuntimeError("Staging HTTP readiness failed through the selected transport (" + last + ").")
        if args.mode == "probe":
            return 0
        # Browser and Node children receive no AWS credentials or runner access tokens.
        child_env = {key: value for key, value in os.environ.items()
                     if not key.startswith(("AWS_", "ACTIONS_", "INPUT_")) and key != "GITHUB_TOKEN"}
        child_env.update(AWS_STUDENT_BASE_URL=base, AWS_DISCOVERY_CONFIRMED="true",
                         AWS_STUDENT_SOURCE_URL=source, QA_TRANSPORT=transport)
        commands = {
            "browser": [sys.executable, "scripts/qa/aws_student_browser.py"],
            "student": [sys.executable, "scripts/qa/aws_student_journey.py"],
            "performance": ["node", "scripts/qa/aws_student_performance.mjs"],
        }
        command = commands[args.mode]
        return subprocess.run(command, env=child_env, check=False).returncode
    finally:
        if process is not None:
            if state["session"]:
                # Explicitly close our own session; do not list or terminate other sessions.
                try:
                    subprocess.run(
                        ["aws", "ssm", "terminate-session", "--region", "eu-north-1",
                         "--session-id", state["session"]],
                        capture_output=True, timeout=20, check=False,
                    )
                except subprocess.TimeoutExpired:
                    print("Session termination API timed out; stopping the local tunnel.", file=sys.stderr)
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
            if reader:
                reader.join(timeout=3)

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        print("Staging connection blocked: " + str(error), file=sys.stderr)
        raise SystemExit(1)
