# Tutor operations records

This is a staging candidate for school-linked learners. A tutor gets an explicit
staff-linked profile and a permanent UUID; status is not inferred from login
events. Older CSV entries still have the Django account ID until the profile is
linked. The four CSV headers remain unchanged.

Records use UUIDs, UTC-aware Django timestamps, and a deleted_at marker.
The internal portal displays timestamps in Africa/Johannesburg. Source and
feedback references are staff-only and not copied into learner exports. No IP
address or copied feedback body is collected here.

The trusted Django login/logout signal writes access history when a linked
profile exists. Video counts read accepted student video_watched events bound
to the exact video ID; no view counter is stored on a video. Other records
provide protected storage and read-only Admin views, not claims that Zoom,
attendance, scheduling, payments, marking or the student frontend already
write them. Wire each existing source with exact identifier and role checks
before exposing it or automating reporting. Do not import live learner data
into Stockholm staging.
