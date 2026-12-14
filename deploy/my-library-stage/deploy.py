"""Guarded My Library staging deployment. No production resources are addressed."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from resolve_staging_curriculum_bucket import resolve

ACCOUNT="110156539003"
REGION="eu-north-1"
CLUSTER="amaris-ecs-staging"
SERVICE="amaris-web-staging-stateless"
ECR="amaris-staging-frontend"
REGISTRY=f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
PURPOSE="my-library-blue-green-r7g-20261214"
IMAGES={
 "backend":("my-library-backend-49239558653-1","sha256:feffc9dfc8844560fc68bac8706eaf27943744361dd6135bcdfa8f745f65478c"),
 "frontend":("my-library-frontend-49239558653-1","sha256:ab5d2e6a94411ca8178fd3c6c3b553260e28773cdf1da032996b4161170129df"),
}
EXPECTED_CURRENT="amaris-staging-admin-native-monitoring-full-candidate:8"
BOOKS=json.loads((ROOT/"backend/content/student_textbook_catalog.json").read_text())["books"]
TASK_FIELDS=("family","taskRoleArn","executionRoleArn","networkMode","containerDefinitions","volumes",
 "placementConstraints","requiresCompatibilities","cpu","memory","pidMode","ipcMode","proxyConfiguration",
 "inferenceAccelerators","ephemeralStorage","runtimePlatform","enableFaultInjection")

def require(ok,message):
    if not ok: raise RuntimeError(message)

def preflight():
    require(os.environ.get("AMARIS_LIVE_QA_ENVIRONMENT")=="staging","Staging environment guard missing")
    require(boto3.client("sts",region_name=REGION).get_caller_identity()["Account"]==ACCOUNT,"Wrong AWS account")
    bucket,source=resolve()
    ecs=boto3.client("ecs",region_name=REGION)
    ec2=boto3.client("ec2",region_name=REGION)
    ecr=boto3.client("ecr",region_name=REGION)
    iam=boto3.client("iam")
    s3=boto3.client("s3",region_name=REGION)
    svc=ecs.describe_services(cluster=CLUSTER,services=[SERVICE])["services"][0]
    require(svc["status"]=="ACTIVE" and svc["serviceName"]==SERVICE,"Expected staging ECS service not active")
    require(svc["launchType"]=="EC2" and svc["deploymentController"]["type"]=="ECS","Unexpected ECS launch/deployment controller")
    require((svc["desiredCount"],svc["runningCount"],svc["pendingCount"])==(2,2,0),"Existing two staging replicas are not healthy")
    require(len(svc["deployments"])==1 and svc["deployments"][0].get("rolloutState")=="COMPLETED","Existing deployment not stable")
    cfg=svc["deploymentConfiguration"]
    require(cfg.get("strategy")=="BLUE_GREEN","Native ECS blue-green is not enabled")
    require(cfg.get("deploymentCircuitBreaker",{}).get("enable") and cfg["deploymentCircuitBreaker"].get("rollback"),"Automatic ECS circuit-breaker rollback missing")
    require(cfg.get("alarms",{}).get("enable") and cfg["alarms"].get("rollback") and len(cfg["alarms"].get("alarmNames",[]))>=1,"CloudWatch alarm rollback missing")
    hooks=cfg.get("lifecycleHooks",[])
    require(any(h.get("targetType")=="PAUSE" and "POST_TEST_TRAFFIC_SHIFT" in h.get("lifecycleStages",[]) and h.get("timeoutConfiguration",{}).get("action")=="ROLLBACK" for h in hooks),"Post-test-traffic rollback hook missing")
    current=svc["taskDefinition"].rsplit("/",1)[-1]
    require(current==EXPECTED_CURRENT,f"Live task revision changed: {current}")
    td=ecs.describe_task_definition(taskDefinition=svc["taskDefinition"],include=["TAGS"])["taskDefinition"]
    require(td.get("taskRoleArn"),"Backend task role missing")
    containers={c["name"]:c for c in td["containerDefinitions"]}
    require({"backend","frontend","cms"}.issubset(containers),"Live container set changed")
    require(containers["backend"].get("memory")==8192 and containers["frontend"].get("memory")==4096,"Live task memory profile changed")
    require(td.get("runtimePlatform",{}).get("cpuArchitecture")=="ARM64","Live task is not ARM64")
    for name,(tag,digest) in IMAGES.items():
        info=ecr.describe_images(repositoryName=ECR,imageIds=[{"imageTag":tag}])["imageDetails"][0]
        require(info["imageDigest"]==digest,f"Immutable {name} image digest does not match tested build")
    # The same 80 curriculum entries must still exist, encrypted, and checksum-correct.
    s3.head_bucket(Bucket=bucket,ExpectedBucketOwner=ACCOUNT)
    pab=s3.get_public_access_block(Bucket=bucket,ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    require(all(pab.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")),"S3 public access block is incomplete")
    seen=set()
    for book in BOOKS:
        if book["key"] in seen: continue
        seen.add(book["key"])
        head=s3.head_object(Bucket=bucket,Key=book["key"],ExpectedBucketOwner=ACCOUNT,ChecksumMode="ENABLED")
        require(head["ContentLength"]==book["bytes"],"Textbook size mismatch")
        require(head.get("ChecksumSHA256")==__import__("base64").b64encode(bytes.fromhex(book["sha256"])).decode(),"Textbook checksum mismatch")
        require(head.get("ServerSideEncryption") in ("AES256","aws:kms","aws:kms:dsse"),"Textbook encryption missing")
    require(len(BOOKS)==80 and len(seen)>=28,"Student textbook catalogue changed")
    org_diagnostics=[]
    try:
        org=boto3.client("organizations",region_name=REGION)
        targets=[ACCOUNT]
        try:
            parents=org.list_parents(ChildId=ACCOUNT)["Parents"]
            targets.extend(p["Id"] for p in parents)
            for parent in parents:
                try: targets.extend(x["Id"] for x in org.list_parents(ChildId=parent["Id"])["Parents"])
                except ClientError: pass
        except ClientError as exc:
            org_diagnostics.append({"parent_lookup":exc.response["Error"]["Code"]})
        for target in dict.fromkeys(targets):
            try:
                policies=org.list_policies_for_target(TargetId=target,Filter="SERVICE_CONTROL_POLICY")["Policies"]
                for policy in policies:
                    detail=org.describe_policy(PolicyId=policy["Id"])["Policy"]["Content"]
                    if isinstance(detail,str): detail=json.loads(detail)
                    for statement in detail.get("Statement",[]):
                        actions=statement.get("Action",[])
                        actions=[actions] if isinstance(actions,str) else actions
                        resources=statement.get("Resource",[])
                        resources=[resources] if isinstance(resources,str) else resources
                        org_diagnostics.append({"target":target,"policy":policy["Name"],"policy_id":policy["Id"],
                            "sid":statement.get("Sid"),"effect":statement.get("Effect"),
                            "actions":actions,"resources":resources,"conditions":statement.get("Condition",{})})
            except ClientError as exc:
                org_diagnostics.append({"target":target,"lookup":exc.response["Error"]["Code"]})
    except Exception as exc:
        org_diagnostics.append({"organizations_api":type(exc).__name__})
    print("ORGANIZATION_S3_POLICY_DIAGNOSTIC:",json.dumps(org_diagnostics,default=str),flush=True)
    role_name=td["taskRoleArn"].rsplit("/",1)[-1]
    cfn=boto3.client("cloudformation",region_name=REGION)
    stack_name="amaris-staging-course-media"
    stack=cfn.describe_stacks(StackName=stack_name)["Stacks"][0]
    require(stack["StackStatus"] in ("CREATE_COMPLETE","UPDATE_COMPLETE"),"Course-media CloudFormation stack is not stable")
    resources=cfn.describe_stack_resources(StackName=stack_name)["StackResources"]
    physical={x["LogicalResourceId"]:x["PhysicalResourceId"] for x in resources}
    require(physical.get("MediaBucket")==bucket,"Curriculum bucket is not owned by the expected staging CloudFormation stack")
    require(physical.get("MediaTaskRole")==role_name,"ECS task role is not owned by the expected staging CloudFormation stack")
    deployed_template=cfn.get_template(StackName=stack_name,TemplateStage="Original")["TemplateBody"]
    print("CLOUDFORMATION_OWNER:",json.dumps({"stack":stack_name,"status":stack["StackStatus"],
        "bucket_resource_matches":physical.get("MediaBucket")==bucket,
        "task_role_resource_matches":physical.get("MediaTaskRole")==role_name,
        "template_has_curriculum_read": "curriculum/v1/*" in json.dumps(deployed_template)},default=str),flush=True)
    role=iam.get_role(RoleName=role_name)["Role"]
    attached=iam.list_attached_role_policies(RoleName=role_name)["AttachedPolicies"]
    inline=iam.list_role_policies(RoleName=role_name)["PolicyNames"]
    print("TASK_ROLE_POLICY_INVENTORY:",json.dumps({"role":role_name,
        "permissions_boundary":role.get("PermissionsBoundary",{}).get("PermissionsBoundaryArn"),
        "attached":[p["PolicyName"] for p in attached],"inline":inline},sort_keys=True),flush=True)
    policy_statements=[]
    for name in inline:
        doc=iam.get_role_policy(RoleName=role_name,PolicyName=name)["PolicyDocument"]
        policy_statements.extend(doc.get("Statement",[]))
    for p in attached:
        meta=iam.get_policy(PolicyArn=p["PolicyArn"])["Policy"]
        doc=iam.get_policy_version(PolicyArn=p["PolicyArn"],VersionId=meta["DefaultVersionId"])["PolicyVersion"]["Document"]
        policy_statements.extend(doc.get("Statement",[]))
    relevant=[]
    for statement in policy_statements:
        actions=statement.get("Action",[])
        actions=[actions] if isinstance(actions,str) else actions
        resources=statement.get("Resource",[])
        resources=[resources] if isinstance(resources,str) else resources
        if any("s3:" in str(x).lower() for x in actions) or statement.get("Effect")=="Deny":
            relevant.append({"sid":statement.get("Sid"),"effect":statement.get("Effect"),
                "actions":actions,"resources":resources,"conditions":statement.get("Condition",{})})
    print("TASK_ROLE_S3_POLICY_STATEMENTS:",json.dumps(relevant,default=str),flush=True)
    try:
        bucket_policy=json.loads(s3.get_bucket_policy(Bucket=bucket,ExpectedBucketOwner=ACCOUNT)["Policy"])
        print("BUCKET_POLICY_STATEMENTS:",json.dumps([{"sid":st.get("Sid"),"effect":st.get("Effect"),
            "principal":st.get("Principal"),"actions":st.get("Action"),"resources":st.get("Resource"),
            "conditions":st.get("Condition",{})} for st in bucket_policy.get("Statement",[])],default=str),flush=True)
    except ClientError as exc:
        print("BUCKET_POLICY_READBACK:",exc.response["Error"]["Code"],flush=True)
    # IAM simulation includes the network and TLS context used by the private ECS subnets.
    sim="not-authorized"
    try:
        context=[{"ContextKeyName":"aws:SecureTransport","ContextKeyValues":["true"],"ContextKeyType":"boolean"}]
        endpoints=ec2.describe_vpc_endpoints(Filters=[{"Name":"service-name","Values":[f"com.amazonaws.{REGION}.s3"]}])["VpcEndpoints"]
        subnets=svc.get("networkConfiguration",{}).get("awsvpcConfiguration",{}).get("subnets",[])
        vpcs={x["VpcId"] for x in ec2.describe_subnets(SubnetIds=subnets)["Subnets"]}
        matching=[e for e in endpoints if e["VpcId"] in vpcs and e["State"]=="available"]
        if matching:
            context.extend([
              {"ContextKeyName":"aws:SourceVpce","ContextKeyValues":[matching[0]["VpcEndpointId"]],"ContextKeyType":"string"},
              {"ContextKeyName":"aws:SourceVpc","ContextKeyValues":[matching[0]["VpcId"]],"ContextKeyType":"string"}])
        response=iam.simulate_principal_policy(PolicySourceArn=td["taskRoleArn"],
            ActionNames=["s3:GetObject"],ResourceArns=[f"arn:aws:s3:::{bucket}/curriculum/v1/caps/grade-12/mathematics/en/textbooks/*"],
            ContextEntries=context)
        decisions={x["EvalDecision"] for x in response["EvaluationResults"]}
        sim=",".join(sorted(decisions))
        print("IAM_SIMULATION_DETAIL:",json.dumps([{"decision":x["EvalDecision"],"missing_context":x.get("MissingContextValues"),
            "decision_details":x.get("EvalDecisionDetails"),"organizations":x.get("OrganizationsDecisionDetail"),
            "boundary":x.get("PermissionsBoundaryDecisionDetail"),"matched":x.get("MatchedStatements",[])} for x in response["EvaluationResults"]],default=str),flush=True)
        print("MEDIA_BUCKET_IAM_DECISION:",sim,flush=True)
        ssm=boto3.client("ssm",region_name=REGION)
        candidate=ssm.get_parameter(Name="/amaris/staging/math-tutor/s3-bucket",WithDecryption=True)["Parameter"]["Value"].strip()
        from upload_reviewed_curriculum_s3 import guard as bucket_guard
        bucket_guard(candidate)
        student_response=iam.simulate_principal_policy(PolicySourceArn=td["taskRoleArn"],
            ActionNames=["s3:GetObject"],ResourceArns=[f"arn:aws:s3:::{candidate}/students/math-tutor/v1/curriculum/v1/*"],
            ContextEntries=[{"ContextKeyName":"aws:SecureTransport","ContextKeyValues":["true"],"ContextKeyType":"boolean"}])
        print("STUDENT_BUCKET_IAM_SIMULATION:",json.dumps([{"decision":x["EvalDecision"],
            "organizations":x.get("OrganizationsDecisionDetail"),"missing_context":x.get("MissingContextValues"),
            "matched":x.get("MatchedStatements",[])} for x in student_response["EvaluationResults"]],default=str),flush=True)
        require(all(x["EvalDecision"]=="allowed" and x.get("OrganizationsDecisionDetail",{}).get("AllowedByOrganizations",True)
                    for x in student_response["EvaluationResults"]),
                "Existing ECS task role is not allowed to read the private student curriculum prefix")
        student_block=s3.get_public_access_block(Bucket=candidate,ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
        require(all(student_block.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")),
                "Student bucket public access block is incomplete")
        report_student_bucket=candidate

    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("AccessDenied","AccessDeniedException"):
            raise
    # Only two tagged r7g.large hosts added for this release may receive replacement tasks.
    arns=ecs.list_container_instances(cluster=CLUSTER,status="ACTIVE")["containerInstanceArns"]
    hosts=ecs.describe_container_instances(cluster=CLUSTER,containerInstances=arns)["containerInstances"]
    ids=[h["ec2InstanceId"] for h in hosts]
    instances={i["InstanceId"]:i for reservation in ec2.describe_instances(InstanceIds=ids)["Reservations"] for i in reservation["Instances"]}
    ready=[]
    for host in hosts:
        instance=instances[host["ec2InstanceId"]]
        tags={x["Key"]:x["Value"] for x in instance.get("Tags",[])}
        resources={x["name"]:x.get("integerValue",0) for x in host["remainingResources"]}
        if tags.get("AmarisTemporaryRelease")==PURPOSE:
            require(instance["InstanceType"]=="r7g.large" and host["agentConnected"],"Unexpected temporary host type or disconnected ECS agent")
            require(host["runningTasksCount"]==0 and host["pendingTasksCount"]==0,"Temporary host is not empty")
            require(resources.get("MEMORY",0)>=12352 and resources.get("CPU",0)>=416,"Temporary host cannot fit the live web task")
            ready.append(host)
    require(len(ready)==2,"Two temporary replacement hosts are not both ready")
    lbs=svc.get("loadBalancers",[])
    require(lbs and all(lb.get("advancedConfiguration",{}).get("alternateTargetGroupArn") for lb in lbs),"ECS blue-green alternate target groups missing")
    report={
      "account":"verified","region":REGION,"cluster":CLUSTER,"service":SERVICE,
      "current_task_definition":current,"desired_running":2,"blue_green":"enabled",
      "rollback_alarm_names":cfg["alarms"]["alarmNames"],"post_test_pause_hook":"verified",
      "task_role_name":td["taskRoleArn"].rsplit("/",1)[-1],"task_role_simulation":sim,
      "curriculum_bucket_source":source,"curriculum_bucket_sha256":hashlib.sha256(bucket.encode()).hexdigest()[:12],
      "student_bucket_candidate_sha256":hashlib.sha256(report_student_bucket.encode()).hexdigest()[:12],
      "textbook_entries":len(BOOKS),"unique_s3_objects_verified":len(seen),
      "images":{k:{"tag":v[0],"digest":v[1]} for k,v in IMAGES.items()},
      "temporary_hosts":[{"instance":h["ec2InstanceId"],"running_tasks":h["runningTasksCount"],
                          "remaining_memory_mib":next(x["integerValue"] for x in h["remainingResources"] if x["name"]=="MEMORY")} for h in ready],
      "load_balancers":[{"container":lb["containerName"],"target_group":lb["targetGroupArn"],
                         "alternate_target_group":lb["advancedConfiguration"]["alternateTargetGroupArn"],
                         "test_listener_rule":lb["advancedConfiguration"].get("testListenerRule"),
                         "production_listener_rule":lb["advancedConfiguration"].get("productionListenerRule")} for lb in lbs],
    }
    print("MY_LIBRARY_DEPLOY_PREFLIGHT:",json.dumps(report),flush=True)
    return ecs,svc,td,bucket,report

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--preflight",action="store_true")
    args=parser.parse_args()
    preflight()
    if args.preflight: return
    raise RuntimeError("Deployment mode not yet enabled")
if __name__=="__main__": main()
