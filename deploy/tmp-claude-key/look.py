"""TEMPORARY, look-only: is a Claude key saved, and does it work? Prints names and yes/no only."""
import json, os, boto3, anthropic
c = lambda n: boto3.client(n, region_name="eu-north-1")
ssm, sm = c("ssm"), c("secretsmanager")
hit = lambda s: any(w in s.lower() for w in ("anthropic", "claude"))
say = lambda *a: print("KEY", *a, flush=True)
found = {f"GitHub secret {n}": os.environ[n] for n in ("ANTHROPIC_API_KEY", "AMARIS_ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "ANTHROPIC_KEY", "AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY") if os.environ.get(n)}
sec = [s["Name"] for p in sm.get_paginator("list_secrets").paginate() for s in p["SecretList"]]
par = [x["Name"] for p in ssm.get_paginator("describe_parameters").paginate() for x in p["Parameters"]]
say("AWS secrets checked", len(sec), "settings checked", len(par))
for n in filter(hit, sec): found["AWS secret " + n] = sm.get_secret_value(SecretId=n).get("SecretString", "")
for n in filter(hit, par): found["AWS setting " + n] = ssm.get_parameter(Name=n, WithDecryption=True)["Parameter"]["Value"]
ecs = c("ecs")
arn = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"][0]["taskDefinition"]
b = next(x for x in ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]["containerDefinitions"] if x["name"] == "backend")
say("website settings naming Claude", [e["name"] for e in b.get("environment", []) + b.get("secrets", []) if hit(e["name"])])
env = next((e["valueFrom"] for e in b.get("secrets", []) if e["name"] == "AMARIS_RUNTIME_ENV"), None)
if env:
    try:
        if ":secret:" in env: txt = sm.get_secret_value(SecretId=env)["SecretString"]
        else: txt = ssm.get_parameter(Name=env.split(":parameter")[-1], WithDecryption=True)["Parameter"]["Value"]
        for l in txt.splitlines():
            k, _, v = l.partition("=")
            if hit(k): found["shared settings file " + k] = v.strip().strip("'\"")
        say("shared settings file read")
    except Exception as e: say("shared settings file", type(e).__name__)
say("Claude keys found", list(found))
for n, v in found.items():
    try: v = next(iter(json.loads(v).values()))
    except Exception: pass
    if not str(v).startswith("sk-ant-"): say(n, "is not a Claude key"); continue
    cl = anthropic.Anthropic(api_key=str(v).strip(), timeout=30)
    for m in ("claude-sonnet-5-6", "claude-opus-5-6"):
        try: r = cl.messages.create(model=m, max_tokens=300, output_config={"effort": "low"}, messages=[{"role": "user", "content": "Reply with OK."}]); say(n, m, r.stop_reason)
        except anthropic.APIStatusError as e: say(n, m, e.status_code, "credit" if "credit" in str(e).lower() else type(e).__name__)
