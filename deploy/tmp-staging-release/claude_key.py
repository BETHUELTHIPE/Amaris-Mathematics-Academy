"""TEMPORARY: keep the saved Claude key in Parameter Store and let only the jobs service's start-up role read it. Prints no value."""
import json, os, urllib.error, urllib.request
import boto3

R, NAME, POLICY = "eu-north-1", "/amaris/staging/assistant/claude-key", "AmarisStagingAssistantClaudeKey"
key = os.environ.get("CLAUDE_KEY", "").strip()
arn = ""
if key:
    ask = urllib.request.Request("https://api.anthropic.com/v1/messages", method="POST",
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                                 data=json.dumps({"model": "claude-haiku-5-5", "max_tokens": 1, "messages": [{"role": "user", "content": "Hi"}]}).encode())
    try:
        with urllib.request.urlopen(ask, timeout=30) as r:
            print("CLAUDE answers", r.status, flush=True)
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        print("CLAUDE refused", e.code, "no credit" if "credit balance" in text else "other reason", flush=True)
    ecs, iam, ssm = (boto3.client(n, region_name=R) for n in ("ecs", "iam", "ssm"))
    svc = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-staging-singleton-jobs"])["services"][0]
    role = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]["executionRoleArn"].split("/")[-1]
    ssm.put_parameter(Name=NAME, Value=key, Type="SecureString", Overwrite=True)
    arn = ssm.get_parameter(Name=NAME)["Parameter"]["ARN"]
    iam.put_role_policy(RoleName=role, PolicyName=POLICY, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Action": "ssm:GetParameters", "Resource": arn,
        "Condition": {"Bool": {"aws:SecureTransport": "true"}, "StringEquals": {"aws:RequestedRegion": R}}}]}))
    print("KEY stored and readable by the jobs start-up role only", flush=True)
else:
    print("KEY not saved in GitHub", flush=True)
with open(os.environ["GITHUB_ENV"], "a") as f:
    f.write(f"CLAUDE_KEY_ARN={arn}\n")
