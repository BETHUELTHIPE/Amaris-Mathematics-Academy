"""Release the website and its background jobs without downtime, or go back to an earlier version.

python deploy/aws/release.py check SITE
python deploy/aws/release.py release SITE --backend sha256:... --frontend sha256:... [--migrate]

"check" reads only. "release" starts two new copies beside the running ones, tests them in private,
and only then sends visitors to them. If a test fails, ECS keeps the running copies and removes the
new ones. To go back, run "release" with the image digests that the last "check" or release printed.

The repository and its Actions logs are public: print outcomes only, never addresses, names or values.
"""

import argparse
import base64
import dataclasses
import datetime
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REGION = "eu-north-1"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
FAILED = {
    "FAILED",
    "STOPPED",
    "ROLLBACK_REQUESTED",
    "ROLLBACK_IN_PROGRESS",
    "ROLLBACK_SUCCESSFUL",
    "ROLLBACK_FAILED",
}
# Real use is a small part of each container's hard limit, so new copies reserve less to fit beside the old ones.
RESERVE = {"backend": 1024, "frontend": 768}
# The image's own command. It starts a page worker again when one stops, which Nitro's starter does not.
COMMANDS = {"frontend": ["node", "cluster.mjs"]}
BACKUP_HOURS = 30
# The jobs remove uploads that the website took in, so the worker uses the website's storage settings.
WORKER_COPIES = ("ACADEMY_MEDIA_BUCKET", "ACADEMY_MEDIA_REGION")


class Refused(Exception):
    """A safety check failed."""


@dataclasses.dataclass(frozen=True)
class Site:
    cluster: str
    website: str
    jobs: str
    images: str
    address: str
    database: str
    payfast: str
    backup_bucket: str
    backup_name: str
    # Private settings a container gets from Parameter Store: (container, setting, parameter). One that is
    # not stored yet is left out, and the website then runs without the feature that needs it.
    private_settings: tuple = ()


SITES = {
    "staging": Site(
        cluster="amaris-ecs-staging",
        website="amaris-web-staging-stateless",
        jobs="amaris-staging-singleton-jobs",
        images="amaris-staging-frontend",
        address="https://16.171.164.5",
        database="amaris_web_staging",
        payfast="sandbox",
        backup_bucket="amaris-staging-db-recovery-",
        backup_name="staging-rds",
        private_settings=(("backend", "SUPABASE_SECRET_KEY", "/amaris/staging/website/supabase-secret-key"),),
    ),
    # Fill this in when the live servers and the domain name exist. Until then a live release is refused.
    "production": None,
}


def need(ok, message):
    if not ok:
        raise Refused(message)


def say(*words):
    print(*words, flush=True)


def wait(label, seconds, ready, pause=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := ready():
            return value
        time.sleep(pause)
    raise Refused(f"{label}: not ready after {seconds} seconds")


def digest_of(definition, container):
    (image,) = [c["image"] for c in definition["containerDefinitions"] if c["name"] == container]
    return image.rsplit("@", 1)[-1]


def next_version(definition, fields, digests, private_settings=()):
    """A copy of a task definition that can be registered, with the given images and private settings."""
    new = {key: value for key, value in definition.items() if key in fields}
    new["containerDefinitions"] = [dict(c) for c in new["containerDefinitions"]]
    for box in new["containerDefinitions"]:
        if box["name"] in digests:
            box["image"] = box["image"].rsplit("@", 1)[0] + "@" + digests[box["name"]]
        if box["name"] in COMMANDS:
            box["command"] = COMMANDS[box["name"]]
        ours = {setting: parameter for container, setting, parameter in private_settings if container == box["name"]}
        if ours:
            kept = [secret for secret in box.get("secrets", []) if secret["name"] not in ours]
            box["secrets"] = kept + [{"name": name, "valueFrom": parameter} for name, parameter in ours.items()]
    return new


def share_settings(website, jobs):
    """Give the job worker the website's current value of each setting in WORKER_COPIES."""
    (backend,) = [c for c in website["containerDefinitions"] if c["name"] == "backend"]
    ours = [setting for setting in backend.get("environment", []) if setting["name"] in WORKER_COPIES]
    names = {setting["name"] for setting in ours}
    boxes = [dict(c) for c in jobs["containerDefinitions"]]
    for box in boxes:
        if box["name"] == "celery-worker" and ours:
            box["environment"] = [s for s in box.get("environment", []) if s["name"] not in names] + ours
    return {**jobs, "containerDefinitions": boxes}


class Release:
    def __init__(self, site, aws):
        self.site = site
        self.ecs, self.elb, self.ecr, self.ssm, self.s3 = (aws(n) for n in ("ecs", "elbv2", "ecr", "ssm", "s3"))

    # What is running

    def service(self, name):
        (row,) = self.ecs.describe_services(cluster=self.site.cluster, services=[name])["services"]
        return row

    def tasks(self, name):
        arns = self.ecs.list_tasks(cluster=self.site.cluster, serviceName=name, desiredStatus="RUNNING")["taskArns"]
        return self.ecs.describe_tasks(cluster=self.site.cluster, tasks=arns)["tasks"] if arns else []

    def definition(self, arn):
        return self.ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]

    def steady(self, name, arn, copies):
        """Exactly these copies of this version run, and all are healthy."""
        service, tasks = self.service(name), self.tasks(name)
        return (
            service["taskDefinition"] == arn
            and (service["desiredCount"], service["runningCount"], service["pendingCount"]) == (copies, copies, 0)
            and len(service["deployments"]) == 1
            and len(tasks) == copies
            and all(t["taskDefinitionArn"] == arn and t.get("healthStatus") == "HEALTHY" for t in tasks)
        )

    def servers_used(self):
        return {t["containerInstanceArn"] for t in self.tasks(self.site.website)}

    def deployments(self):
        reply = self.ecs.list_service_deployments(cluster=self.site.cluster, service=self.site.website, maxResults=10)
        return reply["serviceDeployments"]

    def routed_to(self, rule):
        """The target group that a load balancer rule sends visitors to."""
        (row,) = self.elb.describe_rules(RuleArns=[rule])["Rules"]
        (action,) = [a for a in row["Actions"] if a["Type"] == "forward"]
        if "ForwardConfig" not in action:
            return action["TargetGroupArn"]
        (group,) = [g["TargetGroupArn"] for g in action["ForwardConfig"]["TargetGroups"] if g.get("Weight", 1) > 0]
        return group

    def healthy_targets(self, group):
        targets = self.elb.describe_target_health(TargetGroupArn=group)["TargetHealthDescriptions"]
        return sum(t["TargetHealth"]["State"] == "healthy" for t in targets)

    # Checks before a release

    def room(self, definition):
        """How many more copies fit on the running servers."""
        memory = sum(
            RESERVE.get(c["name"], c.get("memoryReservation", c.get("memory", 0)))
            for c in definition["containerDefinitions"]
        )
        cluster, used, free = self.site.cluster, {}, 0
        pages = self.ecs.get_paginator("list_tasks").paginate(cluster=cluster)
        arns = [arn for page in pages for arn in page["taskArns"]]
        for task in self.ecs.describe_tasks(cluster=cluster, tasks=arns)["tasks"] if arns else []:
            if any(a["type"] == "ElasticNetworkInterface" for a in task["attachments"]):
                used[task["containerInstanceArn"]] = used.get(task["containerInstanceArn"], 0) + 1
        hosts = self.ecs.list_container_instances(cluster=cluster, status="ACTIVE")["containerInstanceArns"]
        for host in self.ecs.describe_container_instances(cluster=cluster, containerInstances=hosts)[
            "containerInstances"
        ]:
            kind = {a["name"]: a.get("value", "") for a in host["attributes"]}.get("ecs.instance-type", "")
            left = {r["name"]: r.get("integerValue", 0) for r in host["remainingResources"]}["MEMORY"]
            # Each copy needs its own network interface: three fit on an *.xlarge, two on a *.large.
            slots = 3 if kind.endswith("xlarge") else 2
            if host["agentConnected"]:
                free += max(
                    0,
                    min(
                        slots - used.get(host["containerInstanceArn"], 0) - host["pendingTasksCount"],
                        left // memory,
                    ),
                )
        return free

    def backup_age(self, now=None):
        """Hours since the newest database backup, or None."""
        now = now or datetime.datetime.now(datetime.UTC)
        (bucket,) = [
            b["Name"] for b in self.s3.list_buckets()["Buckets"] if b["Name"].startswith(self.site.backup_bucket)
        ]
        since = f"daily/{now - datetime.timedelta(days=4):%Y-%m-%d}"
        pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="daily/", StartAfter=since)
        name = re.compile(rf"daily/\d{{4}}-\d\d-\d\d-{re.escape(self.site.backup_name)}-\d+\.dump$")
        times = [o["LastModified"] for page in pages for o in page.get("Contents", []) if name.search(o["Key"])]
        return (now - max(times)).total_seconds() / 3600 if times else None

    def check(self):
        """Refuse unless a release can start now and can be undone. Changes nothing."""
        site = self.site
        website, jobs = self.service(site.website), self.service(site.jobs)
        need(self.steady(site.website, website["taskDefinition"], 2), "Two healthy website copies must be running")
        need(self.steady(site.jobs, jobs["taskDefinition"], 1), "The background jobs must be running and healthy")
        need(
            self.deployments()[0]["status"] in {"SUCCESSFUL", "ROLLBACK_SUCCESSFUL"}, "Another release is still running"
        )
        rules = website["deploymentConfiguration"]
        need(
            rules["strategy"] == "BLUE_GREEN"
            and rules["minimumHealthyPercent"] == 100
            and any(
                h["targetType"] == "PAUSE"
                and "POST_TEST_TRAFFIC_SHIFT" in h["lifecycleStages"]
                and h["timeoutConfiguration"]["action"] == "ROLLBACK"
                for h in rules["lifecycleHooks"]
            ),
            "The service does not pause for the private tests and roll back by itself",
        )
        definition = self.definition(website["taskDefinition"])
        background = self.definition(jobs["taskDefinition"])
        need(self.room(definition) >= 2, "No room for two more website copies on the running servers")
        age = self.backup_age()
        need(
            age is not None and age <= BACKUP_HOURS,
            'The newest database backup is too old: run the workflow "Database backup to S3"',
        )
        say(f"WEBSITE version {definition['revision']}, on {len(self.servers_used())} server(s)")
        say(f"JOBS version {background['revision']}")
        say(f"BACKUP {age:.0f} hours old")
        for part in ("backend", "frontend"):
            say(f"RUNNING {part} {digest_of(definition, part)}")
        need(digest_of(background, "celery-worker") == digest_of(definition, "backend"), "The jobs run another version")
        if path := os.environ.get("GITHUB_OUTPUT"):
            with open(path, "a") as output:
                backend = digest_of(definition, "backend")
                output.write(f"address={site.address}\nimages={site.images}\nbackend={backend}\n")
        return website, definition, jobs, background

    # The release

    def keep_image(self, digest, name):
        """The registry's clean-up rule never removes an image with an inuse- tag."""
        reply = self.ecr.batch_get_image(repositoryName=self.site.images, imageIds=[{"imageDigest": digest}])
        need(reply["images"], f"The {name} image is not in the registry")
        image, run = reply["images"][0], os.environ.get("GITHUB_RUN_ID", "by-hand")
        try:
            self.ecr.put_image(
                repositoryName=self.site.images,
                imageManifest=image["imageManifest"],
                imageManifestMediaType=image["imageManifestMediaType"],
                imageTag=f"inuse-{name}-{run}",
            )
        except self.ecr.exceptions.ImageAlreadyExistsException:
            pass

    def stored_settings(self):
        """The private settings whose parameter exists. Their values are never read here."""
        wanted = self.site.private_settings
        if not wanted:
            return []
        names = [{"Key": "Name", "Values": [parameter for *_, parameter in wanted]}]
        stored = {p["Name"] for p in self.ssm.describe_parameters(ParameterFilters=names)["Parameters"]}
        for container, setting, parameter in wanted:
            say(f"SETTING {setting} for {container}: {'stored' if parameter in stored else 'not stored, left out'}")
        return [row for row in wanted if row[2] in stored]

    def register(self, definition, digests, private_settings=()):
        fields = self.ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
        reply = self.ecs.register_task_definition(**next_version(definition, fields, digests, private_settings))
        return reply["taskDefinition"]["taskDefinitionArn"]

    def test_inside(self, task, mode):
        """Run release_probe.py in a new copy before any visitor reaches it."""
        site = self.site
        (backend,) = [c for c in task["containers"] if c["name"] == "backend"]
        need(re.fullmatch(r"[0-9a-f]{64}", backend["runtimeId"]), "The new copy has no container")
        reply = self.ecs.describe_container_instances(
            cluster=site.cluster, containerInstances=[task["containerInstanceArn"]]
        )
        host = reply["containerInstances"][0]["ec2InstanceId"]
        code = base64.b64encode(Path(__file__).with_name("release_probe.py").read_bytes()).decode()
        run = (
            f"printf '%s' {code} | base64 -d | timeout --kill-after=2 150 docker exec -i {backend['runtimeId']} "
            f"python - {mode} {site.address} {site.database} {site.payfast}"
        )
        command = self.ssm.send_command(
            InstanceIds=[host],
            DocumentName="AWS-RunShellScript",
            TimeoutSeconds=60,
            Parameters={"commands": [run], "executionTimeout": ["165"]},
            Comment="Test a new website copy before visitors reach it",
        )["Command"]["CommandId"]

        def finished():
            try:
                reply = self.ssm.get_command_invocation(CommandId=command, InstanceId=host)
            except self.ssm.exceptions.InvocationDoesNotExist:
                return None
            return None if reply["Status"] in {"Pending", "InProgress", "Delayed"} else reply

        reply = wait("Private tests", 200, finished)
        # Only the probe's own fixed words are public.
        for line in re.findall(r"^PROBE [A-Za-z0-9 _.,-]{1,120}$", reply["StandardOutputContent"], re.M):
            say(line)
        need(reply["Status"] == "Success" and "PROBE PASSED" in reply["StandardOutputContent"], "The private tests")

    def ours(self, known, candidate):
        """This release's own deployment, once ECS lists it."""
        new = [d["serviceDeploymentArn"] for d in self.deployments() if d["serviceDeploymentArn"] not in known]
        if not new:
            return None
        need(len(new) == 1, "Another release started")
        (state,) = self.ecs.describe_service_deployments(serviceDeploymentArns=new)["serviceDeployments"]
        (revision,) = self.ecs.describe_service_revisions(serviceRevisionArns=[state["targetServiceRevision"]["arn"]])[
            "serviceRevisions"
        ]
        need(revision["taskDefinition"] == candidate, "Another release started")
        return state

    def release_website(self, service, definition, digests, migrate):
        name, old = self.site.website, service["taskDefinition"]
        (balancer,) = service["loadBalancers"]
        rules = balancer["advancedConfiguration"]
        before = self.routed_to(rules["productionListenerRule"])
        (after,) = {balancer["targetGroupArn"], rules["alternateTargetGroupArn"]} - {before}
        known = {d["serviceDeploymentArn"] for d in self.deployments()}
        candidate = self.register(definition, digests, self.stored_settings())

        def tested():
            state = self.ours(known, candidate)
            if not state:
                return False
            need(state["status"] not in FAILED | {"SUCCESSFUL"}, "ECS stopped the release before the private tests")
            hooks = [
                h
                for h in state.get("lifecycleHookDetails", [])
                if h["targetType"] == "PAUSE" and h["status"] == "AWAITING_ACTION"
            ]
            if state.get("lifecycleStage") != "POST_TEST_TRAFFIC_SHIFT" or not hooks:
                return False
            new = [t for t in self.tasks(name) if t["taskDefinitionArn"] == candidate]
            need(len(new) == 2 and self.healthy_targets(after) == 2, "Both new copies must be healthy")
            need(self.routed_to(rules["productionListenerRule"]) == before, "Visitors were moved too early")
            self.test_inside(new[0], "migrate" if migrate else "test")
            self.test_inside(new[1], "test")
            self.ecs.continue_service_deployment(
                serviceDeploymentArn=state["serviceDeploymentArn"], hookId=hooks[0]["hookId"], action="CONTINUE"
            )
            return True

        def finished():
            state = self.ours(known, candidate)
            need(state["status"] not in FAILED, "The release failed while ECS was watching it")
            if self.routed_to(rules["productionListenerRule"]) == after:
                self.test_outside()
            return state["status"] == "SUCCESSFUL" and self.steady(name, candidate, 2)

        try:
            self.ecs.update_service(cluster=self.site.cluster, service=name, taskDefinition=candidate)
            wait("New website copies", 720, tested)
            minutes = service["deploymentConfiguration"]["bakeTimeInMinutes"]
            wait("Website release", minutes * 60 + 300, finished)
        except BaseException:
            state = self.ours(known, candidate)
            if state and state["status"] in {"PENDING", "IN_PROGRESS"}:
                self.ecs.stop_service_deployment(
                    serviceDeploymentArn=state["serviceDeploymentArn"], stopType="ROLLBACK"
                )
            if state and state["status"] != "SUCCESSFUL":
                wait("Going back", 660, lambda: self.steady(name, old, 2))
                say("WEBSITE went back to the version that was running")
            raise
        say(f"WEBSITE released version {candidate.rsplit(':', 1)[-1]}")

    def test_outside(self):
        """Ask for a few pages as a visitor does."""
        for path, wanted in (("/", {200}), ("/courses", {200}), ("/login", {200}), ("/admin/login/", {200})):
            need(self.visit(path) in wanted, f"{path} does not open for visitors")

    def visit(self, path):
        try:
            with urllib.request.urlopen(self.site.address + path, timeout=15) as reply:
                return reply.status
        except urllib.error.HTTPError as error:
            return error.code
        except OSError:
            return 0

    def spread(self):
        """ECS puts both new copies on the server the old ones were not on. Give each its own server."""
        name = self.site.website
        if len(self.servers_used()) > 1:
            return
        arn = self.service(name)["taskDefinition"]
        try:
            self.ecs.update_service(cluster=self.site.cluster, service=name, desiredCount=3)
            wait("A third copy", 300, lambda: self.steady(name, arn, 3))
        finally:
            self.ecs.update_service(cluster=self.site.cluster, service=name, desiredCount=2)
        wait("Two copies", 300, lambda: self.steady(name, arn, 2))
        say(f"WEBSITE copies are on {len(self.servers_used())} server(s)")

    def release_jobs(self, service, definition, backend):
        name, old = self.site.jobs, service["taskDefinition"]
        candidate = self.register(definition, {c["name"]: backend for c in definition["containerDefinitions"]})
        try:
            self.ecs.update_service(cluster=self.site.cluster, service=name, taskDefinition=candidate)
            wait("Background jobs", 300, lambda: self.steady(name, candidate, 1))
            (task,) = self.tasks(name)
            time.sleep(120)
            need(
                self.steady(name, candidate, 1) and self.tasks(name)[0]["taskArn"] == task["taskArn"],
                "The background jobs restarted",
            )
        except BaseException:
            self.ecs.update_service(cluster=self.site.cluster, service=name, taskDefinition=old)
            wait("Going back", 300, lambda: self.steady(name, old, 1))
            say("JOBS went back to the version that was running")
            raise
        say(f"JOBS released version {candidate.rsplit(':', 1)[-1]}")

    def release(self, digests, migrate):
        need(all(DIGEST.fullmatch(d or "") for d in digests.values()), "Give both image digests")
        website, definition, jobs, background = self.check()
        need(any(digest_of(definition, part) != d for part, d in digests.items()), "This version is already running")
        for part, digest in digests.items():
            self.keep_image(digest, f"web-{part}")
        self.release_website(website, definition, digests, migrate)
        self.release_jobs(jobs, share_settings(definition, background), digests["backend"])
        self.spread()
        say("RELEASED")


def main(argv, aws):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("check", "release"))
    parser.add_argument("site", choices=sorted(SITES))
    parser.add_argument("--backend")
    parser.add_argument("--frontend")
    parser.add_argument("--migrate", action="store_true", help="apply waiting database changes")
    args = parser.parse_args(argv)
    site = SITES[args.site]
    need(site, f"The {args.site} website has no servers yet. Fill in SITES in deploy/aws/release.py first")
    release = Release(site, aws)
    if args.action == "check":
        release.check()
    else:
        release.release({"backend": args.backend, "frontend": args.frontend}, args.migrate)


if __name__ == "__main__":
    import boto3

    try:
        main(sys.argv[1:], lambda name: boto3.client(name, region_name=REGION))
    except Refused as error:
        sys.exit(f"Stopped: {error}")
