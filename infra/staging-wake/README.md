# Private GitHub wake for Amaris Stockholm staging

Operators with write access can use **Actions → Wake Amaris staging → Run workflow** after this workflow reaches the default branch. The repository and workflow listing can be public; **running it is restricted**. The job will only run on `main`, in the protected `staging-wake` environment, and the wake mode only during 10:00–21:00 South African time. Observe mode is the default and makes no changes.

## Enable in order

1. Verify the two web-only EC2 host IDs from live placement immediately before setup. Exclude both Elastic-IP hosts, all NAT and gateway hosts, and hosts running Airflow, monitoring or workers. Do not publish the selected identifiers in this repository. Verify the most recent rollback images can be pulled before any pause.
2. In GitHub, create a dedicated `staging-wake` environment with deployment branches restricted to `main`. Choose reviewers according to the repository's access policy. Do not copy permanent AWS credentials into this environment.
3. Verify the existing GitHub OIDC provider in the Stockholm staging account. Deploy `role.yml` using the two verified host IDs and tag only those hosts `AmarisStagingPowerRole=web`. Configure the environment variables `STAGING_WAKE_ROLE_ARN`, `STAGING_WEB_HOSTS` (exact pair, separated by a comma), and `STAGING_ORIGIN` (live, certificate-valid IP URL).
4. Merge through normal protection and run **observe** first. Rehearse one controlled sleep/wake with synthetic traffic and verify that the web service returns to two healthy running tasks, with HTTPS and a real signed-in synthetic journey. The wake control starts existing instances, waits for EC2 checks, and restores two web tasks only if this exact service was at zero. It does not create instances or stop anything. If recovery cannot be proven, keep sleeping disabled.

The 21:00–10:00 nightly policy and daytime idle trigger are separate releases. Keep both disabled until independent automatic morning start and gated idle evidence are tested. This workflow is not the morning scheduler and does not permit an out-of-window override. If setup or the wake fails, inspect the Actions result and use the existing staging recovery procedure; do not rerun repeatedly while a deployment is active. Production is out of scope.
