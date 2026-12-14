"""Apply only the curriculum read permission to the existing staging task role."""
import json
import os
import time
from pathlib import Path
import boto3

ACCOUNT="110156539003"
REGION="eu-north-1"
STACK="amaris-staging-course-media"
ROLE="amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC"
BUCKET="amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
RESOURCE=f"arn:aws:s3:::{BUCKET}/curriculum/v1/*"

def main():
    if os.environ.get("AMARIS_LIVE_QA_ENVIRONMENT")!="staging":
        raise RuntimeError("Staging-only policy update")
    cfn=boto3.client("cloudformation",region_name=REGION)
    iam=boto3.client("iam")
    sts=boto3.client("sts",region_name=REGION)
    if sts.get_caller_identity()["Account"]!=ACCOUNT:
        raise RuntimeError("Wrong AWS account")
    stack=cfn.describe_stacks(StackName=STACK)["Stacks"][0]
    if stack["StackStatus"] not in ("CREATE_COMPLETE","UPDATE_COMPLETE"):
        raise RuntimeError("CloudFormation stack is not stable")
    resources=cfn.describe_stack_resources(StackName=STACK)["StackResources"]
    physical={r["LogicalResourceId"]:r["PhysicalResourceId"] for r in resources}
    if physical.get("MediaBucket")!=BUCKET or physical.get("MediaTaskRole")!=ROLE:
        raise RuntimeError("CloudFormation ownership does not match the verified S3 bucket and ECS task role")
    template=Path("deploy/aws/course-media/staging.yml").read_text()
    params=[{"ParameterKey":p["ParameterKey"],"UsePreviousValue":True} for p in stack.get("Parameters",[])]
    name="my-library-curriculum-read-"+os.environ["GITHUB_RUN_ID"]
    result=cfn.create_change_set(StackName=STACK,ChangeSetName=name,ChangeSetType="UPDATE",
        TemplateBody=template,Parameters=params,Capabilities=["CAPABILITY_NAMED_IAM"],
        Description="Add read-only access to the private curriculum/v1 textbook prefix for the ECS task role")
    arn=result["Id"]
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        change=cfn.describe_change_set(StackName=STACK,ChangeSetName=arn)
        status=change["Status"]
        if status in ("CREATE_COMPLETE","FAILED"): break
        time.sleep(5)
    if status=="FAILED":
        reason=change.get("StatusReason","")
        if "didn't contain changes" in reason.lower() or "no updates" in reason.lower():
            print("CLOUDFORMATION_ROLE_POLICY_ALREADY_CURRENT")
        else:
            raise RuntimeError("CloudFormation change set failed: "+reason[:300])
    else:
        changes=change.get("Changes",[])
        summary=[{"action":x["ResourceChange"]["Action"],"type":x["ResourceChange"]["ResourceType"],
                  "logical_id":x["ResourceChange"]["LogicalResourceId"],
                  "replacement":x["ResourceChange"].get("Replacement")} for x in changes]
        print("POLICY_CHANGESET_REVIEW:",json.dumps(summary))
        if len(changes)!=1 or summary[0]!={"action":"Modify","type":"AWS::IAM::Role",
                                             "logical_id":"MediaTaskRole","replacement":"False"}:
            cfn.delete_change_set(StackName=STACK,ChangeSetName=arn)
            raise RuntimeError("Refusing CloudFormation change set outside a single non-replacing task-role policy modification")
        cfn.execute_change_set(StackName=STACK,ChangeSetName=arn)
        cfn.get_waiter("stack_update_complete").wait(StackName=STACK,WaiterConfig={"Delay":10,"MaxAttempts":60})
    updated=iam.get_role_policy(RoleName=ROLE,PolicyName="PrivateAcademyMedia")["PolicyDocument"]
    statements=updated.get("Statement",[])
    match=[s for s in statements if s.get("Sid")=="StudentTextbookReadOnly"]
    if len(match)!=1 or match[0].get("Effect")!="Allow" or match[0].get("Action")!="s3:GetObject" or match[0].get("Resource")!=RESOURCE:
        raise RuntimeError("Least-privilege curriculum read policy did not appear on the ECS task role")
    print("ECS_ROLE_CURRICULUM_ALLOW:",json.dumps({"role":ROLE,"resource":RESOURCE,"action":"s3:GetObject","condition":match[0].get("Condition")}))
    sim=iam.simulate_principal_policy(PolicySourceArn=f"arn:aws:iam::{ACCOUNT}:role/{ROLE}",
        ActionNames=["s3:GetObject"],ResourceArns=[RESOURCE],
        ContextEntries=[{"ContextKeyName":"aws:SecureTransport","ContextKeyValues":["true"],"ContextKeyType":"boolean"}])
    decisions=[{"decision":x["EvalDecision"],"organizations":x.get("OrganizationsDecisionDetail")} for x in sim["EvaluationResults"]]
    print("ECS_ROLE_ORGANIZATION_ACCESS:",json.dumps(decisions))
    if not all(x["EvalDecision"]=="allowed" and x.get("OrganizationsDecisionDetail",{}).get("AllowedByOrganizations",True) for x in sim["EvaluationResults"]):
        raise RuntimeError("Role policy is prepared, but AWS Organizations still blocks textbook S3 reads. ECS rollout remains stopped.")
    print("ECS_ROLE_CURRICULUM_READ_READY")

if __name__=="__main__":
    main()
