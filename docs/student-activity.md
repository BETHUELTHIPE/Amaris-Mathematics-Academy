# School learner activity

The supplied tutor/student field specification is applied to the school-linked
learner path. Profiles reuse the permanent enrollment UUID and read identity,
grade, institution and date of birth from the protected roster rather than
duplicating them in the event tables. Consent comes from guardian-confirmation
or adult first-login facts; access and sponsor status are read from genuinely
settled invoice seats for that learner and institution. The monitoring snapshot
does not confer access. No names, email addresses, IPs or free-text feedback are
copied into activity rows.

Verified school sign-in and sign-out are recorded, and accepted lesson opens
project into a lesson view. A known tutor lesson must be published and assigned
to the exact learner before it contributes to tutor subject progress. Existing
Academy opens retain the exact Academy lesson ID. Merely opening a lesson is
not completion. Attendance and assignment use the shared tutor records, not
duplicates. Soft-deleted values stay in the database; operational reads exclude
them where used for progress. Django stores aware times and displays SAST.

Video phases, worksheet attempts, assessment outcomes and uploads have private
schemas, and the subject summary is recalculated from current linked records.
No phases, attendance, scores or completion are inferred from client requests
or a paid invoice. These other write paths and the separate retail/Supabase
identity flows still need source adapters and live acceptance. Nothing here
sends mail, provisions students, promotes to production or moves real learner
data into Stockholm.
