# Student reschedule requests (AWS draft)

**Default: OFF.** `STUDENT_RESCHEDULE_REQUESTS_ENABLED` is a Django setting; the private
booking status response controls whether the confirmed booking page shows the
entry link. Do not enable it in a shared environment until the academy assigns a
superuser to review requests and there is a verified way to confirm Zoom and the
calendar without leaving inconsistent bookings. Test-only enablement does not
authorize a rollout.

## Student flow

From a confirmed booking, choose **Request a new class time**. Available candidates
belong to the same tutor, curriculum, subject, level and class duration, and both
times must be more than 24 hours away. The 24-hour cutoff and same-tutor rule
are inherited conservative compatibility defaults from the earlier rescheduling
draft #424, not a newly approved academy-wide policy. Confirm them with the
owner before enablement.

The API validates the original slot ID and current verified payment, checks
target availability under PostgreSQL locks, and persists one pending request per
booking. It does not reserve the requested slot. The student can cancel the exact
request; a stale browser tab cannot cancel a later request. If a slot becomes
inactive or the review window closes, the request can still be cancelled.

## Staff and providers

Django Admin exposes a read-only Student reschedule requests queue to
superusers. The presence of a request does not authorize staff to change a slot
through an unrelated direct database write. Use the original booking until a
separate audited completion flow can verify the replacement Zoom meeting and
calendar event, rebuild the correct reminder, and deliver a new confirmation.
This draft deliberately does not move the booking, alter its invoice/payment,
send mail, or call Zoom/Calendar. There is no automatic confirmation.

### Why automatic confirmation is not wired

The existing slot stores the Zoom join URL and local timestamps, not a provider-
verified meeting identifier/host/time binding. The existing Zoom endpoint accepts
signed attendance callbacks; it is not a scheduler. There is no Google Calendar
event/calendar ID, ETag, or typed Calendar sync service in this release lineage.
Before completion can move a booking, persist and verify the relevant meeting
and Calendar event references, ownership, requested start/end and time zone.
Verify provider state and fresh slot availability before the atomic move.

Class confirmation email markers also gate existing invoice access. Do not reset
them or repurpose the one-per-course-payment outbox. Add a separate idempotent
reschedule-notice ledger with per-recipient delivery status, and replace the
reminder only after the schedulers agree. The guarded default does not accept a
manual "provider verified" checkbox.

The additive `0033_student_reschedule_requests` migration depends on sealed
`0032_tutor_manual_eft_audit` and enables PostgreSQL RLS with no public or
browser-role table grants. Reconcile migration leaves additively when integrating
with independent subscription work; never rewrite migrated history.
