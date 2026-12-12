# AI Tutor live monitor

Django superusers can open **AI Tutor live monitor** under Operations monitoring.
The read-only dashboard polls every 15 seconds while the browser tab is visible.
A recent pulse means **an opted-in verified paid learner used the visible AI Tutor workspace**.
It is not a list of online accounts, attendance, or every keystroke. Leaving or opting out
clears current presence when the request reaches the server; otherwise it falls out
of the live roster after 90 seconds. Payment reversal or inactive status removes
admission immediately independently of that expiry.

The presence table stores only one student foreign key and a last-seen timestamp.
The staff dashboard shows daily rotating pseudonyms, not names, email addresses,
questions, IPs, original work, marks, or raw account IDs. The attendance count
covers eligible recent pulses; the newest 50 pseudonyms are listed. The stage
chart shows milestones in the most recent 250 activities **assigned** in the previous
24 hours, and discloses truncation. A stage is unavailable if its workflow fields
haven't been deployed; it is never reported as a fabricated zero. Presence is
independent of stored class activity milestones and applies no changes to reports.

`AMARIS_MATH_TUTOR_PRESENCE_ENABLED` is off by default. Do not enable until the
Airflow rehearsal proves periodic cleanup with `python manage.py prune_math_tutor_presence`
and confirms the student-facing consent controls before each browser session.
Cleanup removes stale rows older than five minutes in bounded batches of 500.
The 90-second visibility window is enforced on every read; it is not a guarantee
of storage deletion if the scheduler is paused or cleanup is not executed. Keep
the feature disabled while cleanup isn't running in the destination environment.
On disabling, the roster immediately hides; keep cleanup running until empty.
There are no live identities, provider calls, public endpoint calls, or
production settings in the acceptance test fixtures.
