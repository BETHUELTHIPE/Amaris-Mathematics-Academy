"""Look over staging and the live site for faults and security problems. Reads only; changes nothing.

python scripts/watch/system_watch.py REPORT_FILE

The Actions log is public, so only totals are printed. The findings go to REPORT_FILE, which the workflow
encrypts for whoever asked for the run.
"""

import datetime
import json
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

REGION = "eu-north-1"
STAGING = "https://16.171.164.5"
LIVE = "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site"
WEBSITE_LOGS = "/ecs/amaris-staging/monitored-apps-v1"
JOB_LOGS = "/amaris/mathematics-academy/staging"
BACKUPS = {"staging": ("staging", "staging-rds"), "production": ("production",)}
PUBLIC_PORTS = {80, 443}
# Sign-in and permission changes that deserve a look. Names only; who did it is in the report.
SENSITIVE = (
    "ConsoleLogin",
    "CreateUser",
    "CreateAccessKey",
    "CreateLoginProfile",
    "AttachUserPolicy",
    "PutUserPolicy",
    "AttachRolePolicy",
    "UpdateAssumeRolePolicy",
    "DeactivateMFADevice",
    "StopLogging",
    "DeleteTrail",
    "AuthorizeSecurityGroupIngress",
    "PutBucketPolicy",
    "DeletePublicAccessBlock",
    "PutBucketPublicAccessBlock",
    "ModifyDBInstance",
    "DeleteDBInstance",
)
ORDER = ("CRITICAL", "WARNING", "UNKNOWN", "NOTE", "OK")


def open_ports(groups):
    """Ports the whole internet may reach, other than the website's own."""
    found = []
    for group in groups:
        for rule in group["IpPermissions"]:
            world = [r for r in rule.get("IpRanges", []) if r["CidrIp"] == "0.0.0.0/0"]
            world += [r for r in rule.get("Ipv6Ranges", []) if r["CidrIpv6"] == "::/0"]
            first, last = rule.get("FromPort", 0), rule.get("ToPort", 65535)
            if world and not (first == last and first in PUBLIC_PORTS):
                found.append((group["GroupId"], group["GroupName"], rule["IpProtocol"], first, last))
    return found


def newest_backup(keys, site):
    """Newest object for one site. "staging" must not match "staging-rds"."""
    pattern = re.compile(rf"daily/\d{{4}}-\d\d-\d\d-{re.escape(site)}-\d+\.dump$")
    return max((when for key, when in keys if pattern.search(key)), default=None)


def tidy(line):
    """Shorten a log line and remove what may be personal or secret."""
    line = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", line)
    line = re.sub(r"[A-Za-z0-9_\-]{32,}", "<long>", line)
    return re.sub(r"\d{5,}", "<number>", line)[:300]


def failed_job(line):
    """Name and error of a background job that stopped with an error, from Celery's log line."""
    # The log driver wraps each line in JSON and adds a time, which would make every failure look different.
    found = re.search(r"Task ([\w.]+)\[[^\]]*\] raised unexpected: (.*?)(?:\\n)?(?:\",\"stream\"|$)", line)
    return f"{found[1]}: {tidy(found[2])[:160]}" if found else tidy(line)


class Watch:
    def __init__(self, aws, now):
        self.aws, self.now, self.rows = aws, now, []

    def add(self, level, area, text):
        self.rows.append((level, area, text))

    def run(self, *checks):
        for check in checks:
            try:
                check()
            except Exception as error:  # one failed look must not hide the others
                self.add("UNKNOWN", check.__name__, f"could not look: {type(error).__name__}: {str(error)[:250]}")

    def page(self, area, url, wanted=(200,), headers=False):
        request = urllib.request.Request(url, headers={"User-Agent": "system-watch"})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                status, sent = reply.status, reply.headers
        except urllib.error.HTTPError as error:
            status, sent = error.code, error.headers
        except (OSError, ValueError) as error:
            self.add("CRITICAL", area, f"{url} does not answer: {type(error).__name__}: {error}")
            return
        level = "OK" if status in wanted else "CRITICAL" if status >= 500 else "WARNING"
        self.add(level, area, f"{url} answered {status}")
        if headers:
            names = ("strict-transport-security", "x-content-type-options", "content-security-policy")
            missing = [name for name in names if not sent.get(name)]
            if missing:
                self.add("NOTE", area, f"{url} sends no {', '.join(missing)}")

    def websites(self):
        self.page("staging website", STAGING + "/", headers=True)
        self.page("staging website", STAGING + "/admin/login/", headers=True)
        # These must never be served.
        for path in ("/.env", "/.git/config"):
            self.page("staging private files", STAGING + path, wanted=(400, 403, 404))
        self.page("live website", LIVE + "/", wanted=(200, 401, 403), headers=True)

    def certificate(self):
        host = STAGING.removeprefix("https://")
        with socket.create_connection((host, 443), timeout=20) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as secure:
                end = ssl.cert_time_to_seconds(secure.getpeercert()["notAfter"])
        days = (end - self.now.timestamp()) / 86400
        # The certificate lasts about six days and should renew with some days left.
        level = "CRITICAL" if days < 1 else "WARNING" if days < 2 else "OK"
        self.add(level, "certificate", f"staging certificate has {days:.1f} days left")

    def alarms(self):
        rows = [
            a
            for p in self.aws("cloudwatch").get_paginator("describe_alarms").paginate()
            for a in p.get("MetricAlarms", []) + p.get("CompositeAlarms", [])
        ]
        for a in rows:
            if a["StateValue"] == "ALARM":
                self.add("CRITICAL", "alarm", f"{a['AlarmName']} since {a['StateUpdatedTimestamp']:%d %b %H:%M} UTC")
            if not a.get("ActionsEnabled") or not a.get("AlarmActions"):
                self.add("NOTE", "alarm", f"{a['AlarmName']} e-mails nobody")
        self.add("OK", "alarm", f"{len(rows)} alarms read")
        sns = self.aws("sns")
        for topic in sns.list_topics()["Topics"]:
            subscriptions = sns.list_subscriptions_by_topic(TopicArn=topic["TopicArn"])["Subscriptions"]
            confirmed = [s for s in subscriptions if s["SubscriptionArn"].startswith("arn:")]
            name = topic["TopicArn"].split(":")[-1]
            self.add("NOTE", "alarm e-mail", f"{name}: {len(confirmed)} confirmed of {len(subscriptions)}")

    def servers(self):
        ec2 = self.aws("ec2")
        states = {}
        for page in ec2.get_paginator("describe_instances").paginate():
            for r in page["Reservations"]:
                for i in r["Instances"]:
                    name = next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), i["InstanceId"])
                    states[i["InstanceId"]] = (name, i["State"]["Name"])
        self.add("NOTE", "servers", ", ".join(f"{n}={s}" for n, s in sorted(states.values())))
        for s in ec2.describe_instance_status()["InstanceStatuses"]:
            bad = [s[k]["Status"] for k in ("InstanceStatus", "SystemStatus") if s[k]["Status"] != "ok"]
            if bad:
                self.add("CRITICAL", "servers", f"{states[s['InstanceId']][0]} status {bad}")

    def services(self):
        ecs = self.aws("ecs")
        for cluster in ecs.list_clusters()["clusterArns"]:
            names = [a for p in ecs.get_paginator("list_services").paginate(cluster=cluster) for a in p["serviceArns"]]
            for start in range(0, len(names), 10):
                for s in ecs.describe_services(cluster=cluster, services=names[start : start + 10])["services"]:
                    level = "OK" if s["runningCount"] >= s["desiredCount"] else "CRITICAL"
                    text = f"{s['serviceName']} {s['runningCount']}/{s['desiredCount']} running, "
                    text += f"{len(s['deployments'])} deployment(s), {s['taskDefinition'].rsplit('/', 1)[-1]}"
                    self.add(level, "service", text)
            stopped = ecs.list_tasks(cluster=cluster, desiredStatus="STOPPED")["taskArns"]
            if stopped:
                for t in ecs.describe_tasks(cluster=cluster, tasks=stopped[:100])["tasks"]:
                    if "Scaling activity" in t.get("stoppedReason", ""):
                        continue  # a normal release
                    codes = {c["name"]: c.get("exitCode") for c in t["containers"]}
                    self.add("NOTE", "stopped task", f"{t['group']}: {t.get('stoppedReason', '')[:160]} {codes}")

    def databases(self):
        cloudwatch = self.aws("cloudwatch")
        for d in self.aws("rds").describe_db_instances()["DBInstances"]:
            name = d["DBInstanceIdentifier"]
            self.add("OK" if d["DBInstanceStatus"] == "available" else "CRITICAL", name, d["DBInstanceStatus"])
            if d["PubliclyAccessible"]:
                self.add("CRITICAL", name, "can be reached from the internet")
            if not d["StorageEncrypted"]:
                self.add("WARNING", name, "storage is not encrypted")
            if d["BackupRetentionPeriod"] < 1:
                self.add("WARNING", name, "has no automatic backups")
            points = cloudwatch.get_metric_statistics(
                Namespace="AWS/RDS",
                MetricName="FreeStorageSpace",
                Dimensions=[{"Name": "DBInstanceIdentifier", "Value": name}],
                StartTime=self.now - datetime.timedelta(hours=1),
                EndTime=self.now,
                Period=3600,
                Statistics=["Minimum"],
            )["Datapoints"]
            if points:
                free = points[-1]["Minimum"] / d["AllocatedStorage"] / 2**30
                self.add("CRITICAL" if free < 0.1 else "OK", name, f"{free:.0%} of storage free")

    def backups(self):
        s3 = self.aws("s3")
        buckets = [b["Name"] for b in s3.list_buckets()["Buckets"]]
        since = f"daily/{self.now - datetime.timedelta(days=4):%Y-%m-%d}"
        for environment, sites in BACKUPS.items():
            (bucket,) = [b for b in buckets if b.startswith(f"amaris-{environment}-db-recovery-")]
            pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="daily/", StartAfter=since)
            keys = [(o["Key"], o["LastModified"]) for p in pages for o in p.get("Contents", [])]
            for site in sites:
                newest = newest_backup(keys, site)
                if newest is None:
                    self.add("CRITICAL", "backup", f"{site}: none in the last 4 days")
                    continue
                hours = (self.now - newest).total_seconds() / 3600
                self.add("CRITICAL" if hours > 50 else "OK", "backup", f"{site}: newest is {hours:.0f} hours old")

    def file_copies(self):
        cloudwatch, functions = self.aws("cloudwatch"), self.aws("lambda")
        for page in functions.get_paginator("list_functions").paginate():
            for f in page["Functions"]:
                total = {}
                for metric in ("Invocations", "Errors"):
                    points = cloudwatch.get_metric_statistics(
                        Namespace="AWS/Lambda",
                        MetricName=metric,
                        Dimensions=[{"Name": "FunctionName", "Value": f["FunctionName"]}],
                        StartTime=self.now - datetime.timedelta(hours=24),
                        EndTime=self.now,
                        Period=86400,
                        Statistics=["Sum"],
                    )["Datapoints"]
                    total[metric] = int(sum(p["Sum"] for p in points))
                level = "WARNING" if total["Errors"] else "OK"
                self.add(level, "function", f"{f['FunctionName']}: {total} in 24 hours")

    def website_errors(self):
        start = int((self.now - datetime.timedelta(hours=6)).timestamp() * 1000)
        pattern = "?page_crashed ?Traceback ?CRITICAL ?SIGKILL ?DisallowedHost ?SuspiciousOperation"
        pages = (
            self.aws("logs")
            .get_paginator("filter_log_events")
            .paginate(
                logGroupName=WEBSITE_LOGS,
                startTime=start,
                filterPattern=pattern,
                PaginationConfig={"MaxItems": 500},
            )
        )
        seen = {}
        for page in pages:
            for event in page["events"]:
                line = tidy(event["message"])
                seen[line] = seen.get(line, 0) + 1
        level = "WARNING" if seen else "OK"
        self.add(level, "website log", f"{sum(seen.values())} notable lines in 6 hours")
        for line, count in sorted(seen.items(), key=lambda x: -x[1])[:15]:
            self.add("NOTE", "website log", f"{count}x {line}")

    def background_jobs(self):
        start = int((self.now - datetime.timedelta(hours=6)).timestamp() * 1000)
        pages = (
            self.aws("logs")
            .get_paginator("filter_log_events")
            .paginate(
                logGroupName=JOB_LOGS,
                startTime=start,
                filterPattern='"raised unexpected"',
                PaginationConfig={"MaxItems": 500},
            )
        )
        seen, last = {}, {}
        for page in pages:
            for event in page["events"]:
                job = failed_job(event["message"])
                seen[job] = seen.get(job, 0) + 1
                last[job] = max(last.get(job, 0), event["timestamp"])
        self.add("WARNING" if seen else "OK", "background jobs", f"{sum(seen.values())} failed in 6 hours")
        for job, count in sorted(seen.items(), key=lambda x: -x[1])[:15]:
            when = datetime.datetime.fromtimestamp(last[job] / 1000, datetime.UTC)
            self.add("NOTE", "background jobs", f"{count}x, last at {when:%H:%M} UTC, {job}")

    def website_traffic(self):
        """The load balancers count requests by the kind of answer they got."""
        cloudwatch = self.aws("cloudwatch")
        total = {}
        for metric in ("RequestCount", "HTTPCode_Target_4XX_Count", "HTTPCode_Target_5XX_Count", "HTTPCode_ELB_5XX_Count"):
            total[metric] = 0
            for row in cloudwatch.list_metrics(Namespace="AWS/ApplicationELB", MetricName=metric)["Metrics"]:
                if [d["Name"] for d in row["Dimensions"]] != ["LoadBalancer"]:
                    continue
                points = cloudwatch.get_metric_statistics(
                    Namespace="AWS/ApplicationELB",
                    MetricName=metric,
                    Dimensions=row["Dimensions"],
                    StartTime=self.now - datetime.timedelta(hours=6),
                    EndTime=self.now,
                    Period=21600,
                    Statistics=["Sum"],
                )["Datapoints"]
                total[metric] += int(sum(p["Sum"] for p in points))
        requests, refused, failed, unreachable = total.values()
        level = "OK"
        if not requests:
            level = "UNKNOWN"  # the monitoring tools alone make some, so none means nothing was counted
        elif failed + unreachable > 20 or refused > max(200, requests / 4):
            level = "WARNING"
        text = f"{requests} requests in 6 hours: {refused} refused, {failed} failed, {unreachable} not answered"
        self.add(level, "website traffic", text)

    def admin_sign_ins(self):
        """The website writes these two lines itself, in backend/amaris_cms/admin_sign_in.py."""
        logs = self.aws("logs")
        start = int((self.now - datetime.timedelta(hours=6)).timestamp() * 1000)
        for event, limit in (("admin_sign_in_failed", 10), ("admin_sign_in_blocked", 1)):
            pages = logs.get_paginator("filter_log_events").paginate(
                logGroupName=WEBSITE_LOGS,
                startTime=start,
                filterPattern=f'"{event}"',
                PaginationConfig={"MaxItems": 1000},
            )
            count = sum(len(page["events"]) for page in pages)
            self.add("WARNING" if count >= limit else "OK", "admin sign-in", f"{count} {event} in 6 hours")

    def files_open_to_public(self):
        s3 = self.aws("s3")
        missing = 0
        for bucket in [b["Name"] for b in s3.list_buckets()["Buckets"]]:
            try:
                block = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
                closed = all(block.values())
            except s3.exceptions.ClientError as error:
                if error.response["Error"]["Code"] != "NoSuchPublicAccessBlockConfiguration":
                    raise
                closed = False
            if closed:
                continue
            missing += 1
            try:
                public = s3.get_bucket_policy_status(Bucket=bucket)["PolicyStatus"]["IsPublic"]
            except s3.exceptions.ClientError:
                public = False
            grants = s3.get_bucket_acl(Bucket=bucket)["Grants"]
            public = public or any("AllUsers" in g["Grantee"].get("URI", "") for g in grants)
            level = "CRITICAL" if public else "WARNING"
            self.add(level, "file storage", f"{bucket}: {'PUBLIC' if public else 'public access is not blocked'}")
        self.add("OK", "file storage", f"{missing} buckets without a full public block")

    def open_doors(self):
        ec2 = self.aws("ec2")
        groups = [g for p in ec2.get_paginator("describe_security_groups").paginate() for g in p["SecurityGroups"]]
        used = {
            g["GroupId"]
            for p in ec2.get_paginator("describe_network_interfaces").paginate()
            for i in p["NetworkInterfaces"]
            for g in i["Groups"]
        }
        for group, name, protocol, first, last in open_ports(groups):
            level = "CRITICAL" if group in used else "NOTE"
            where = "in use" if group in used else "not in use"
            self.add(level, "open port", f"{name} ({group}, {where}): {protocol} {first}-{last} from anywhere")
        self.add("OK", "open port", f"{len(groups)} firewall groups read")

    def accounts(self):
        iam = self.aws("iam")
        summary = iam.get_account_summary()["SummaryMap"]
        # Without a password or keys nobody can sign in as root, so two-step sign-in has nothing to protect.
        if summary.get("AccountPasswordPresent") and not summary.get("AccountMFAEnabled"):
            self.add("CRITICAL", "AWS account", "the root user has no two-step sign-in")
        if summary.get("AccountAccessKeysPresent"):
            self.add("CRITICAL", "AWS account", "the root user has access keys")
        for page in iam.get_paginator("list_users").paginate():
            for u in page["Users"]:
                name = u["UserName"]
                # The organization hides whether a user has a password, so "without" may mean a key-only user.
                if not iam.list_mfa_devices(UserName=name)["MFADevices"]:
                    self.add("WARNING", "AWS account", f"{name} has no two-step sign-in")
                for k in iam.list_access_keys(UserName=name)["AccessKeyMetadata"]:
                    age = (self.now - k["CreateDate"]).days
                    used = iam.get_access_key_last_used(AccessKeyId=k["AccessKeyId"])["AccessKeyLastUsed"]
                    last = used.get("LastUsedDate")
                    text = f"{name} key ..{k['AccessKeyId'][-4:]} {k['Status']}, {age} days old, last used {last}"
                    self.add("WARNING" if k["Status"] == "Active" and age > 180 else "NOTE", "AWS account", text)

    def recent_changes(self):
        since = self.now - datetime.timedelta(hours=26)
        # Sign-ins and account changes are recorded in us-east-1.
        for region in (REGION, "us-east-1"):
            trail = self.aws("cloudtrail", region)
            for event in SENSITIVE:
                rows = trail.lookup_events(
                    LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": event}],
                    StartTime=since,
                    EndTime=self.now,
                    MaxResults=20,
                )["Events"]
                for row in rows:
                    detail = json.loads(row["CloudTrailEvent"])
                    result = (detail.get("responseElements") or {}).get("ConsoleLogin") or detail.get("errorCode")
                    who = f"{row.get('Username', 'unknown')} from {detail.get('sourceIPAddress')}"
                    when = f"{row['EventTime']:%d %b %H:%M}"
                    self.add("NOTE", "AWS activity", f"{when} {event} by {who} {result or ''}".strip())
        names = [t["Name"] for t in self.aws("cloudtrail").describe_trails()["trailList"]]
        self.add("NOTE", "AWS activity", f"permanent trails: {names or 'none'}")


def main():
    import boto3

    def aws(name, region=REGION):
        return boto3.client(name, region_name=region)

    now = datetime.datetime.now(datetime.UTC)
    w = Watch(aws, now)
    w.run(
        w.websites,
        w.certificate,
        w.alarms,
        w.servers,
        w.services,
        w.databases,
        w.backups,
        w.file_copies,
        w.website_errors,
        w.background_jobs,
        w.website_traffic,
        w.admin_sign_ins,
        w.files_open_to_public,
        w.open_doors,
        w.accounts,
        w.recent_changes,
    )
    rows = sorted(w.rows, key=lambda row: ORDER.index(row[0]))
    lines = [f"Looked at {now:%Y-%m-%d %H:%M} UTC", *(" | ".join(row).replace("\n", " ") for row in rows)]
    Path(sys.argv[1]).write_text("\n".join(lines) + "\n")
    print("Look finished:", len(rows), "results")
    return 0


if __name__ == "__main__":
    sys.exit(main())
