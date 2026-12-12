# Student and tutor workflow control room

The Student Workflow Trackers and Tutor Workflows screens show numbered steps
from persisted Django evidence, with a responsive progress summary. The
summary describes only the displayed sample and counts no step as complete
merely because its record was created. Waiting, needs attention, and not
applicable are different states. While the page is visible, it refreshes about
every 15 seconds. A working Airflow endpoint is not a dependency for these
live Django records.

## Coverage

- Students: profiles, live-class bookings, course checkout, course progress,
  requested videos, attendance/homework, invoices, payment notifications,
  and Library publication.
- Tutors: active Zoom class signals, availability, bookings, lesson videos,
  requested video fulfilment, attendance/homework, Library uploads, course
  assignments, personnel forms, earnings, and payouts/receipts.

These flows describe the current staging models. They do not infer an actual
Zoom session without a matching recorded host signal, actual viewing from
playback entitlement, settlement from a checkout, inbox placement from an
outbox entry, or support for an unshipped workflow.

## Airflow contract

There are 20 read-only DAGs with 66 numbered evidence stages, plus a validation
task in each DAG. Every DAG starts paused and has no catch-up. Counts use the
latest bounded sample of up to 100 records per workflow, not cohort totals.
The exporter sends only stage counts plus schema and observation metadata.
The DAG rejects unknown fields, wrong totals, oversize input, and snapshots
from a different time window. There are no student names, emails, file keys,
payment identifiers, answers, or student database credentials in Airflow.

Run the Django management command `export_workflow_snapshot --directory DIR`
from the application's environment near each UTC quarter-hour boundary. Its
output is an immutable, private `snapshot-YYYYMMDDTHHMMZ.json`. The DAGs
schedule validation three minutes after each boundary and expect the
corresponding snapshot under `/run/amaris-workflow-snapshots`. Delivery to
that read-only location requires a separately verified private transport
between the two ECS applications; do not enable the DAGs before that succeeds.
The Airflow-private ECS role does not gain access to the application database.

[PostgreSQL and mobile browser checks](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48993408426/job/150692908927)
and [Airflow DAG processor and aggregate contract checks](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48993408426/job/150692908675)
cover this candidate. A protected browser launch from the running Django
Admin is an independent deployment gate.
