# Tutor Workflows

Superusers open **Django Admin → Operations monitoring → Tutor Workflows**.
The dashboard refreshes approximately every 15 seconds while visible, without
a worker or scheduler. The charts count active members of the Tutors group and
recorded course-video uploads across today and the previous six local dates.
Operational cards link to the existing records; absence of an event is not an
attendance verdict, and a receipt marker is not inbox verification.

## Enable Zoom presence after staging verification

Apply the additive `0034_tutor_zoom_presence` migration to the selected database
before enabling the feature. The existing participant-joined student attendance
path is unchanged. Keep `ZOOM_TUTOR_PRESENCE_ENABLED` false until the staging Zoom
app's existing authenticated attendance endpoint receives both
`meeting.participant_joined` and `meeting.participant_left`. Reuse the configured
attendance webhook secret and account ID; do not log payloads or credentials.
The tutor must sign into the academy Zoom account and host the meeting with the
email on their approved Amaris tutor account. Zoom must send the participant's
authenticated Zoom user ID as well as the matching host ID and email. Missing,
unmatched or ambiguous events do not confirm anyone's presence.

For acceptance, create a paid sandbox fixture booking with the approved tutor,
open the dashboard, join as host, leave, and rejoin before the end of the booking.
Check Zoom evidence then absence of the active indicator within a refresh cycle.
Also verify an unmatched account stays unconfirmed. Disable the flag if leave
events do not arrive. Replays and old events cannot override newer departures;
a host marker never extends beyond the scheduled end. The system stores only
the last matched signal per booking, not a meeting log, call content or actual
teaching activity. A matched join marks evidence of a host joining, not ongoing
instruction; a missing current booking is not an off-duty declaration.

No Zoom changes or live calls run as part of repository tests.
