# Paid school access to Academy courses and videos

This is a staging candidate. Nothing in this change switches ECS traffic, sends email, changes production, or grants an individual retail purchase.

## Included courses

- **Django Admin → School course grants** requires an MFA-verified superuser. An enabled grant adds a published Academy course to the school plan. Nothing is included by default; an unlisted course, a future/draft lesson, or a disabled grant stays unavailable.
- **School learner dashboard → Included Academy courses** uses the existing verified Django learner session. Every list, lesson, and video request independently requires a current paid seat in the recorded billing cohort. A staff/Supabase-only session, an unpaid seat, a different course path, or expired coverage cannot use these routes. No email matching, retail enrolment, checkout, or booking privilege is created.
- A published private S3 video in the managed `academy-media/videos/<uuid-hex>.<mp4|m4v|webm>` prefix can stream via the same-origin, authenticated video route. Alternate providers and legacy/public URLs are not exposed. Single byte ranges are supported; large requests are read in bounded chunks. Every HTTP media request rechecks access, rather than returning a reusable S3 URL. Browser controls omit a download action, but no web player can guarantee prevention of screen capture or client-side copying.
- Opening an authorized lesson records `lesson_opened`. A successful media fetch records `video_requested` once per learner/video in a short window; it never claims completion, duration watched or attendance. The existing attendance event names remain blocked unless an exact authenticated identity and independently verified Zoom/provider participation are wired in. Neither booking status nor a clicked meeting link is proof of attendance.

## Stockholm staging verification configuration

Use only the established `eu-north-1` staging account and existing infrastructure. The feature is disabled unless explicitly enabled.

| Setting | Value or purpose |
|---|---|
| `SCHOOLS_ACADEMY_ENABLED` | Default false. |
| `SCHOOLS_ACADEMY_SYNTHETIC_ONLY` | Default true; requires staging, a reserved `example.test` learner/guardian and institution contact, and courses with a `school-qa-` slug. |
| `SCHOOLS_ACADEMY_VIDEO_REGION` | `eu-north-1` for the synthetic Stockholm gate. |
| `SCHOOLS_ACADEMY_VIDEO_BUCKET` / `SCHOOLS_ACADEMY_VIDEO_OWNER` | Verified private media bucket name and AWS owner ID. No placeholder is usable at runtime; the request checks the expected bucket owner and refuses unencrypted media. |
| `SCHOOLS_ACADEMY_RESIDENCY_VERIFIED` | Default false. Non-synthetic access additionally requires verified data residency and a Cape Town ECS and media region; do not use real learner profiles for this Stockholm pilot. |

Before activation, apply migration 0012 to a disposable database, verify private table protection and the browser flow, then qualify the intended stage image, task roles and encrypted test object. For the web task, allow only `s3:GetObject` under the verified Academy video prefix (plus any KMS use strictly needed to read that prefix), not upload, deletion, or bucket-wide privileges. Keep the existing staging routes and rollback candidate available. Do not route real learners or production into this test.

The synthetic Chromium check uses actual Django login/seat settlement and the HTTP media route with a bounded synthetic VP8 object response; Chromium decodes and plays a generated colour card. It does not prove IAM, private S3 delivery on a live ECS task, or video quality/load at class scale.

## Directory work

See [source verification](verification/school-directory-sources-2026-12-14.md) and the [IEB review-only cross-check](verification/ieb-dbe-review-candidates-2026-12-14.csv). Four Tshwane South campus provider codes were independently corroborated. National TVET campus coverage, college-level CET identifiers and the official IEB-to-EMIS mapping are not represented as verified or imported. No staging claims were activated from review evidence.
