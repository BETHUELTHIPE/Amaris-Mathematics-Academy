# Student AI Tutor correction-video workflow

The student dashboard presents eight steps with a status message when a
stage changes to complete. Upload and marking are reported separately. An
optional video progresses through requested → ready → in progress → watched.
Review-held marks do not generate new playback progress or notices.

The dashboard reports browser playback rather than attention or attendance.
It records a continuous prefix, first and latest actual advancement, and
completion only following playback end, minimum wall time and sufficient
coverage. Merely opening the player, seeking ahead, reloading or replaying a
progress request does not establish completion. No lesson files, marks or
solutions are included in the email.

The existing notification worker may send a letterhead congratulations
after completion, or one letterhead resume reminder after 48 hours since
the last recorded playback progress. The worker rechecks the active paid
student, correction access, and verified recipient fingerprint. An SMTP
uncertain outcome is not blindly retried as a second email. Neither email
is sent by the private Airflow runtime; the paused classroom audit carries
only aggregate status counts.

Both `AMARIS_MATH_CLASSROOM_WATCH_ENABLED` and
`AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED` default off. For an approved
release, confirm the protected HTTPS dashboard origin, apply migration 0043,
and accept the complete flow with synthetic fixtures and a separately
authorized email recipient. Do not enable live emails as part of testing.

- Completion subject: “Well done on finishing your Amaris correction lesson.”
- Resume subject: “Your Amaris correction lesson is ready to finish.”

[Backend candidate tests](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48995577544/job/150699845976)
exercise owner isolation, completion and the notification rules with
local-memory mail.
