"""Read-only discovery of the user-authorized Amaris ECS staging environment."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import re
import socket

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging"
ALLOWED = {
    ("sts", "get-caller-identity"),
    ("ecs", "describe-clusters"),
    ("ecs", "list-services"),
    ("ecs", "describe-services"),
    ("ecs", "describe-task-definition"),
    ("ecs", "list-tasks"),
    ("ecs", "describe-tasks"),
    ("ecs", "describe-container-instances"),
    ("elbv2", "describe-target-groups"),
    ("elbv2", "describe-target-health"),
    ("elbv2", "describe-load-balancers"),
    ("elbv2", "describe-listeners"),
    ("acm", "describe-certificate"),
    ("elbv2", "describe-rules"),
    ("cloudfront", "list-distributions"),
    ("ec2", "describe-instances"),
    ("ec2", "describe-network-interfaces"),
    ("ec2", "describe-security-groups"),
    ("ssm", "describe-instance-information"),
}

def aws(service, operation, *arguments):
    if (service, operation) not in ALLOWED:
        raise RuntimeError("Only read-only AWS discovery operations are allowed.")
    command = ["aws", service, operation, "--region", REGION, "--output", "json", "--no-cli-pager", *arguments]
    result = subprocess.run(command, text=True, capture_output=True, timeout=60, check=False)
    if result.returncode:
        marker = "An error occurred ("
        code = result.stderr.split(marker, 1)[1].split(")", 1)[0] if marker in result.stderr else "CLI_ERROR"
        raise RuntimeError(f"AWS {service}.{operation} failed ({code}). Check credentials and read permissions.")
    return json.loads(result.stdout)

def public_url(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        if parsed.port:
            host += f":{parsed.port}"
        return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
    except ValueError:
        return None

def describe_service(service):
    record = {
        "name": service["serviceName"],
        "status": service.get("status"),
        "desired": service.get("desiredCount"),
        "running": service.get("runningCount"),
        "pending": service.get("pendingCount"),
        "ecs_exec_enabled": service.get("enableExecuteCommand", False),
        "task_definition": service.get("taskDefinition"),
        "containers": [],
        "load_balancers": [],
        "running_tasks": [],
        "warnings": [],
    }
    definition = aws(
        "ecs", "describe-task-definition", "--task-definition", service["taskDefinition"],
        "--query",
        "taskDefinition.{arn:taskDefinitionArn,containers:containerDefinitions[].{name:name,image:image,ports:portMappings,public:environment[?name=='PUBLIC_SITE_URL'||name=='CMS_API_URL'||name=='PAYFAST_MODE'||name=='PORT']}}",
    )
    for container in definition.get("containers", []):
        info = {"name": container["name"], "image": container.get("image"), "ports": container.get("ports", []), "public_settings": {}}
        for setting in container.get("public") or []:
            name, value = setting["name"], setting.get("value", "")
            if name.endswith("_URL"):
                cleaned = public_url(value)
                if cleaned:
                    info["public_settings"][name] = cleaned
            elif name == "PAYFAST_MODE" and value in {"sandbox", "live"}:
                info["public_settings"][name] = value
            elif name == "PORT" and value.isdigit():
                info["public_settings"][name] = value
        record["containers"].append(info)
    for target in service.get("loadBalancers", []):
        group = target.get("targetGroupArn")
        if not group:
            continue
        try:
            groups = aws("elbv2", "describe-target-groups", "--target-group-arns", group)
            for item in groups.get("TargetGroups", []):
                for arn in item.get("LoadBalancerArns", []):
                    balances = aws("elbv2", "describe-load-balancers", "--load-balancer-arns", arn)
                    for balance in balances.get("LoadBalancers", []):
                        details = {"ip_address_type": balance.get("IpAddressType"), "dns": balance.get("DNSName"), "scheme": balance.get("Scheme"), "state": balance.get("State", {}).get("Code"), "listeners": []}
                        listeners = aws("elbv2", "describe-listeners", "--load-balancer-arn", arn)
                        for listener in listeners.get("Listeners", []):
                            entry = {"protocol": listener.get("Protocol"), "port": listener.get("Port"), "certificate_domains": []}
                            for certificate in listener.get("Certificates", []):
                                try:
                                    cert = aws("acm", "describe-certificate", "--certificate-arn", certificate["CertificateArn"])
                                    entry["certificate_domains"] = cert.get("Certificate", {}).get("SubjectAlternativeNames", [])
                                except RuntimeError:
                                    record["warnings"].append("Certificate domain discovery unavailable.")
                            details["listeners"].append(entry)
                        record["load_balancers"].append(details)
        except RuntimeError as error:
            record["warnings"].append(str(error))
    tasks = aws("ecs", "list-tasks", "--cluster", CLUSTER, "--service-name", service["serviceName"], "--desired-status", "RUNNING")
    arns = tasks.get("taskArns", [])
    if arns:
        data = aws("ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", *arns[:10])
        for task in data.get("tasks", []):
            record["running_tasks"].append({
                "task_arn": task.get("taskArn"),
                "status": task.get("lastStatus"),
                "health": task.get("healthStatus"),
                "ecs_exec_enabled": task.get("enableExecuteCommand", False),
                "containers": [
                    {"name": item.get("name"), "runtime_id": item.get("runtimeId"), "status": item.get("lastStatus"), "health": item.get("healthStatus")}
                    for item in task.get("containers", [])
                ],
            })
    return record

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/aws-staging/discovery.json")
    args = parser.parse_args()
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        if not os.environ.get(name):
            raise RuntimeError(f"GitHub Actions secret {name} is missing or unavailable to this job.")
    if os.environ["AWS_ACCESS_KEY_ID"].startswith("ASIA") and not os.environ.get("AWS_SESSION_TOKEN"):
        raise RuntimeError("Temporary AWS credentials also require the AWS_SESSION_TOKEN secret.")
    account = aws("sts", "get-caller-identity", "--query", "Account")
    if account != ACCOUNT:
        raise RuntimeError("AWS credentials belong to a different account; no ECS resources were inspected.")
    clusters = aws("ecs", "describe-clusters", "--clusters", CLUSTER)
    selected = [item for item in clusters.get("clusters", []) if item.get("clusterArn") == CLUSTER]
    if not selected:
        raise RuntimeError("The authorized ECS staging cluster was not found.")
    listed = aws("ecs", "list-services", "--cluster", CLUSTER)
    arns = listed.get("serviceArns", [])
    records = []
    for offset in range(0, len(arns), 10):
        result = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", *arns[offset:offset+10])
        if result.get("failures"):
            raise RuntimeError("ECS could not describe one or more selected staging services.")
        records.extend(describe_service(service) for service in result.get("services", []))
    report = {
        "account": ACCOUNT,
        "region": REGION,
        "cluster": CLUSTER,
        "cluster_status": selected[0].get("status"),
        "service_count": len(records),
        "services": records,
        "scope": "read-only AWS discovery; no deployments, commands, payments or student-data writes",
    }
    candidates = sorted({
        "http://" + balance["dns"]
        for service in records if service.get("running", 0) > 0
        for balance in service["load_balancers"]
        if balance.get("scheme") == "internet-facing" and balance.get("state") == "active"
        and any(listener.get("protocol") == "HTTP" and listener.get("port") == 80 for listener in balance["listeners"])
    })
    report["browser_base_url"] = candidates[0] if len(candidates) == 1 else None
    if report["browser_base_url"] and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            stream.write("base_url=" + report["browser_base_url"] + "\n")
    # Prefer an HTTPS CloudFront distribution whose default origin is this ALB.
    report["cdn_candidates"] = []
    for origin in candidates:
        dns = urlsplit(origin).hostname
        query = ("DistributionList.Items[?Origins.Items[?DomainName=='" + dns + "']]."
                 "{domain:DomainName,aliases:Aliases.Items,origins:Origins.Items[].{id:Id,domain:DomainName},default_origin:DefaultCacheBehavior.TargetOriginId,enabled:Enabled,status:Status}")
        try:
            distributions = aws("cloudfront", "list-distributions", "--query", query)
            for distribution in distributions or []:
                default_matches = any(item.get("domain") == dns and item.get("id") == distribution.get("default_origin") for item in distribution.get("origins", []))
                if not default_matches or not distribution.get("enabled"):
                    continue
                hosts = [host for host in (distribution.get("aliases") or []) if "*" not in host]
                hosts.append(distribution["domain"])
                report["cdn_candidates"].extend("https://" + host for host in hosts)
        except RuntimeError as error:
            report.setdefault("warnings", []).append(str(error))
    report["proxy_configured"] = any(os.environ.get(key) for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"))
    report["endpoint_checks"] = []
    selected = None
    for candidate in list(dict.fromkeys(report["cdn_candidates"] + candidates)):
        probe = {"url": candidate}
        try:
            addresses = socket.getaddrinfo(urlsplit(candidate).hostname, 443 if candidate.startswith("https:") else 80, type=socket.SOCK_STREAM)
            probe["address_families"] = sorted(set("IPv6" if item[0] == socket.AF_INET6 else "IPv4" for item in addresses))
        except OSError as error:
            probe["dns_error"] = type(error).__name__
        try:
            request = Request(candidate + "/", headers={"User-Agent": "Amaris-Staging-QA/1.0"})
            with urlopen(request, timeout=15) as response:
                content = response.read(8192).decode("utf-8", errors="replace")
                probe.update(status=response.status, content_type=response.headers.get("Content-Type", ""))
                title = re.search(r"<title[^>]*>(.*?)</title>", content, re.I | re.S)
                if title:
                    probe["title"] = " ".join(title.group(1).split())[:120]
                if response.status == 200 and "text/html" in probe["content_type"] and selected is None:
                    selected = candidate
        except HTTPError as error:
            probe["status"] = error.code
        except (URLError, TimeoutError, OSError) as error:
            probe["error"] = type(error).__name__
            reason = getattr(error, "reason", None)
            if reason:
                probe["reason_type"] = type(reason).__name__
                probe["reason"] = str(reason).splitlines()[0][:240]
                probe["errno"] = getattr(reason, "errno", None)
        report["endpoint_checks"].append(probe)
    report["ssm_instances"] = []
    try:
        instances = aws("ec2", "describe-instances", "--filters", "Name=ip-address,Values=16.171.164.5", "--query", "Reservations[].Instances[].{id:InstanceId,state:State.Name,type:InstanceType,private_ip:PrivateIpAddress,ipv6:NetworkInterfaces[].Ipv6Addresses[].Ipv6Address,vpc:VpcId}")
        for instance in instances:
            managed = aws("ssm", "describe-instance-information", "--filters", "Key=InstanceIds,Values=" + instance["id"], "--query", "InstanceInformationList[].{id:InstanceId,ping:PingStatus,platform:PlatformType,agent:AgentVersion}")
            report["ssm_instances"].append({"instance": instance, "ssm": managed})
    except RuntimeError as error:
        report.setdefault("warnings", []).append(str(error))
    tunnel_available = any(
        item["instance"]["id"] == "i-02855f007d15af597" and
        item["instance"].get("state") == "running" and
        any(node.get("ping") == "Online" for node in item["ssm"])
        for item in report["ssm_instances"]
    ) and "http://amaris-staging-alb-1489821288.eu-north-1.elb.amazonaws.com" in candidates
    transport = "direct" if selected else ("ssm" if tunnel_available else "")
    report["transport"] = transport
    report["browser_base_url"] = selected or ("http://127.0.0.1:4310" if tunnel_available else None)
    report["student_test_status"] = "READY_TO_TEST" if selected else ("SSM_CONNECTION_PENDING" if tunnel_available else "BLOCKED_NO_REACHABLE_ENDPOINT")
    # A previous candidate output is superseded by the last value for this key.
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            stream.write("base_url=" + (report["browser_base_url"] or "") + "\n")
            stream.write("transport=" + transport + "\n")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print("AMARIS_AWS_DISCOVERY=" + json.dumps(report, separators=(",", ":")))
    return 0 if transport else 2

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Discovery blocked: {error}", file=sys.stderr)
        raise SystemExit(1)
