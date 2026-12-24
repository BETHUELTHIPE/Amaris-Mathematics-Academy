"""TEMPORARY, look-only: how does the deployed media stack differ from the file in main? Account numbers are hidden by GitHub's mask and here."""
import difflib, json, re, boto3
cf = boto3.client("cloudformation", region_name="eu-north-1")
body = cf.get_template(StackName="amaris-staging-course-media", TemplateStage="Original")["TemplateBody"]
body = body if isinstance(body, str) else json.dumps(body, indent=1)
for line in difflib.unified_diff(body.splitlines(), open("deploy/aws/course-media/staging.yml").read().splitlines(), "deployed", "main", lineterm=""):
    print("|", re.sub(r"\d{12}", "ACCOUNT", line))
