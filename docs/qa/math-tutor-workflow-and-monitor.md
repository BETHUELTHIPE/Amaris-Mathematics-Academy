# AI Tutor journey, progress and monitoring

The application writes and reads student milestones directly from the Django
database. It does not wait for Airflow to present the next step. Airflow is the
background scheduler for reconciliation and housekeeping. A paused DAG does
not imply either that Airflow runs on ECS or that it has removed stored rows.

- The student sees the assignment, writing acknowledgement, private upload
  receipt, mark, worked correction, optional recorded lesson and completion.
  The acknowledgement is not proof of handwriting. An upload receipt means
  the server saved the student's file, not that transcription succeeded.
  Praise for being on time is based on the server's deadline comparison.
- Student topic charts show assessed practice against the 80% mark. Reviews and
  withdrawals do not count; the grades are practice feedback, not school grades.
- A short-lived presence signal is available only in the paid AI Tutor. It is
  off by default in the tab and a student may turn it off. The visible workspace
  sends a minimal signal after interaction; it does not send document names,
  typed text, scores, or recordings. Idle or background tabs do not ping.
  The admin view measures *recent* activity, not all signed-in accounts, and is
  limited to an academy superuser. Display expiry and physical cleanup are
  different; validate scheduled cleanup before activation.
- A correction lesson is recorded, not an actual video call or evidence that
  the student has watched the lesson. Airflow does not fabricate completion
  or perform expensive AI calls.

Test with disposable PostgreSQL, Redis, S3 protocol emulation and synthetic
Auth, payments, transcription, and voice. Start the protected release only
after verifying AWS runtime, API credits, secure feature flags, actual
scheduled cleanup and rollback. These drafts do not alter ECS, provision
resources, send learner data to AI, or contact students and parents.
