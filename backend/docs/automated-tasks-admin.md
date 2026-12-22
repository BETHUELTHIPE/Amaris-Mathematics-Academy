# Automated tasks in Django Admin

Open **Django Admin → Automated tasks** from the home page or private
monitoring dashboard. Only an active Django superuser can use this page.

- **Registered here** comes from the Django Celery app's actual task registry,
  including Celery built-ins. Configured Beat entries are also listed even
  if the web process does not have a matching task.
- The **Beat schedule** column shows configuration, not proof that the
  scheduler is deployed or active. The queue shown is the configured
  default or explicit schedule queue, not a measurement of routing.
- **Check live workers** queries the configured Celery broker and adds
  task names reported by responding workers plus current running, reserved
  and ETA counts. It never starts, changes, revokes or retries a task.
  Missing or partial replies are labeled. These counts are not broker
  queue depth; no reply is not proof that there are no workers.
- The page displays names and counts only, not arguments, results, task IDs,
  worker hostnames or raw exceptions. When configured, the existing
  Flower link opens recent events; neither page is a complete historical
  audit of every execution.

## Staging checklist

Use a verified Django superuser on each Stockholm staging replica. Confirm
the catalog and deployed Beat configuration, then check workers on the
verified staging broker. Compare task types and active/reserved status to
the worker control plane. Validate an ordinary staff account gets 403.
No production changes, task dispatches, email sends or queue changes are
needed for the read-only acceptance. If remote control is unavailable,
the offline catalog should still display.

The current Stockholm admin is based on a separate operations workspace.
For that workspace, start from the exact running image, apply
`deploy/automated-tasks-staging/admin-overlay.patch` only if its context
matches, and copy the new `amaris_cms/celery_admin.py` and
`templates/admin/amaris_automated_tasks.html`. The patch was checked
against the known workspace source commit `94194f8c`, not applied to the
running service. Do not replace the operations workspace files with
their main-branch variants.
