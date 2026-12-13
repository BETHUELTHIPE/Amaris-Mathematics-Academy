# Marketing drafts (Django Admin)

1. Apply the Django migrations in the target environment through the usual release workflow.
2. Sign in as a Django superuser and open **Marketing drafts → Campaign briefs**.
3. Enter a brief and choose **Save and continue editing**. The second section shows the
   announcement, SMS/WhatsApp text, word/character counts, missing details, and the
   optional 50-second vertical storyboard. An incomplete brief can be saved.
4. Verify the source facts and the registration destination, then use the list action
   **Mark selected briefs reviewed**. Missing details and copy-length violations block review.
   Changing the brief removes its reviewed status.

The workspace assembles copy from staff-approved inputs. It does not call an AI provider
or infer curriculum content. For a maths example, enter only brief-approved wording and
LaTeX checked against the source material. Storyboards show text and graphics only.
No publishing or delivery, S3 uploads, recurring jobs, public APIs, or personal
information collection are added. Campaign dates are advisory.

A fictional campaign is included as an **optional** fixture
(`python manage.py loaddata example_marketing_draft` in a fresh local demo database);
it is not auto-imported at deployment. Run `python manage.py test marketing` for the tests.

## Automatic fortnightly runs (AWS ECS staging only)

- Use one verified campaign brief per date, choose whether it includes video, tick **Allow this
  brief to be scheduled on AWS ECS staging**, then mark it reviewed. A changed brief needs
  re-review. The verified Register page is required. SMS is preview only and is never sent.
- Set `AMARIS_CAMPAIGN_ANCHOR_DATE=2026-12-27` and invoke
  `python manage.py stage_marketing_campaign` daily via the dedicated **amaris-staging-campaign**
  ECS task on the existing Stockholm staging cluster. This checks the next slot in a seven-day
  preparation window and schedules it for 09:00 South African time, 14 days apart. It skips
  missing briefs; it rejects conflicting approved briefs; it never backfills missed slots.
- The dedicated task (not the web replicas) needs the verified staging PostgreSQL project and
  existing private announcements S3 bucket, carried in `AMARIS_CAMPAIGN_STAGING_DB_PROJECT`
  and `AMARIS_CAMPAIGN_STAGING_BUCKET`. Set `AMARIS_CAMPAIGN_TARGET=aws-ecs-staging`.
  The command checks ECS metadata, DB project, and the AWS-only media adapter before writing.
  Do not use production credentials. The task needs scope-limited S3 PutObject/GetObject.
- The task image needs FFmpeg/FFprobe with libx264 and AAC, eSpeak NG (or FFmpeg with libflite), plus DejaVu Sans.
  Use the verified staging backend image as its base, preserving the AWS announcement adapter.
  Apply marketing migration 0003 on staging before enabling the schedule. Test a disposable
  reviewed staging brief, both browser sizes and both replicas, no early access, duplicate
  invocation, S3 content, and cleanup. Supply existing ECS network and execution/task roles;
  do not add hosts or wake the general Celery/Airflow email schedules.
- Video cycles produce a captioned 9:16 MP4 and verify S3 bytes before the database transaction.
  No-video cycles post text only. S3 writes are content-addressed and conditional. A failed
  transaction can leave an unreferenced private object; reconcile against media records before
  removing it. The two-week campaign ledger prevents duplicate posts.
- Stop future generation by disabling the scheduler. To withdraw a queued staging post,
  unpublish it in Announcements; the ledger prevents it from being recreated automatically.
  This does not connect the public site to staging or change any production resources.

For hands-off cycles, set `AMARIS_CAMPAIGN_REUSABLE_BRIEF_ID` to one explicitly approved
brief with **Reuse until** filled in. When no dated brief exists, the task rotates original
headlines and video hooks using only that brief's approved facts. A dated approved brief wins.
The reusable brief must be valid until the new post expires; no campaign is generated after
its approval period. Existing unpublished media drafts are never modified.

Staging web rollout: carry forward only the Announcements cache-decorator change from
`content/views.py` into the verified staging source; do not replace the existing AWS-aware
media handler or switch the web image to the PR's older source base. Deploy compatible
marketing admin code so authorized staff can review or withdraw scheduled campaigns.
The scheduled job is a private awsvpc EC2 task. Set its task-level limits and private
log routing using existing configuration; verify a task can be placed without scaling
or preempting the web/worker services. The scheduler role should permit only RunTask
against the dedicated task definition and only the relevant ECS cluster, plus PassRole
for the task's exact execution and task roles.

`deploy/ecs/staging-campaign-task.yml` defines the task and isolated scheduler role using
existing role ARNs, secret ARN references and an existing CloudWatch log group. Review a
staging CloudFormation change set with `CAPABILITY_NAMED_IAM` before execution. Verify
the scheduler trust only allows its dedicated staging schedule group and use the stack's
exact task definition and scheduler role outputs in `staging-campaign-schedule.yml`.
Use the scheduler's default disabled state until the one-shot ECS acceptance is green.

The dedicated role is now declared separately in `deploy/ecs/staging-campaign-role.yml`.
The task uses only one dedicated, encrypted staging `DATABASE_URL` reference and generates
an ephemeral Django signing key for the batch process. Do not reuse the web task's full
runtime bundle: it can contain payment, notification, and other unrelated configuration.
Set the GitHub Staging environment variable `AMARIS_CAMPAIGN_DB_SECRET_ARN` to the database-only
reference (the ARN, not the connection string). Verify that only the task execution role
can retrieve it as required. No campaign schedules are created or enabled without a task.
