# AWS student workflow QA

Target: `arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging`.

The AWS staging student QA workflow consumes GitHub Actions secrets
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` directly on the runner.
Temporary credentials additionally need `AWS_SESSION_TOKEN`. Secret values are
never read through GitHub APIs or written into source, logs or artifacts.

The first job is read-only discovery. It verifies the AWS account before
inspecting the selected cluster, running services/tasks, container ports,
allowlisted public URL settings, load-balancer listeners and certificate
domains. It does not retrieve Secrets Manager values, change ECS services,
execute commands, create infrastructure, submit payments, or modify student
records. It runs in the existing GitHub `staging` environment and honors its
approval and secret-access rules.

The JSON artifact contains sanitized metadata and candidate endpoints only.
It is discovery evidence, not evidence that end-to-end tests passed. Browser,
authentication, sandbox payment, mobile/tablet/desktop, accessibility and
performance tests follow after identifying the actual student staging endpoint.
