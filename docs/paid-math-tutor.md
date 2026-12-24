# Paid Student AI Mathematics Tutor (staging candidate)
 
This is separate from the public Amaris Assistant. A verified Supabase student
and a positive provider-verified payment are checked on **every** solve and
narration request. Eligibility includes an active/completed paid course,
a confirmed/completed paid Zoom booking, or a paid requested video still in its
fulfilment workflow. Pending, cancelled, refunded course, other owners'
payments, and zero-value course enrollments do not grant access. No new checkout
or fee is introduced. Current records do not model the refund lifecycle for all
live classes and video requests; reconcile that entitlement before a public
launch if those sales can be refunded outside the app.
 
## Student experience
- Type one question, attach handwriting or a photo (JPEG/PNG/WebP, 1 GB and 64 megapixels), or
  choose a textbook, worksheet or exam PDF (up to 1 GB). Select up to six
  pages per question. The full original is archived to private S3. Django validates the document and extracts the specified pages. Only
  the selected pages are passed to the model. Images are resized and
  re-encoded without their original metadata. A larger scan that still exceeds
  12 MiB after extracting its pages needs fewer pages or a compressed copy.
- The written response uses LaTeX for typeset maths, and distinguishes
  clarification from a completed solution. It includes a final-answer check;
  this is an AI check, not an assurance of correctness or a symbolic proof.
- Optional lesson recording presents the same ordered explanations on a
  whiteboard with synthetic narration and built-in captions. The browser records
  the video then saves it to the private S3 vault. Browser recording support is
  required. The generated lesson and original upload are retained privately.
 
## Activation and release hold
- Keep `AMARIS_MATH_TUTOR_ENABLED=false` until explicitly approved. Use a
  dedicated restricted OpenAI project/API key from AWS Secrets Manager or SSM,
  never a GitHub Actions variable or browser environment value. Set
  `AMARIS_MATH_TUTOR_API_KEY` and a vision/PDF and structured-output capable
  `AMARIS_MATH_TUTOR_MODEL`. Review processing and retention for student work
  and children with the school before sending any real upload to the provider.
  Requests use `store:false`; this isn't a promise about provider retention.
- Set `AMARIS_MATH_TUTOR_SPEECH_MODEL` only after confirming the model is active
  on `/v1/audio/speech` and supports the configured voice and delivery
  instructions. Keep narration off while the provider path is unverified.
- Use the shared staging Redis configuration. Rate limits fail closed if the
  quota store cannot be reached. Initial caps: 4 solves/student/hour,
  60 solves/site/hour, 40 narration clips/student/hour, and 240/site/hour.
  Set a provider project budget and alert before staging enablement.
- Validate on the exact staging images and isolated paid test accounts. Use
  known answers for handwriting, a scan, a later PDF page, geometry, notation
  ambiguity and common algebra/calculus mistakes; both teacher review and
  signed-in mobile/desktop audio-video checks are still required. Verify gateway
  upload limits, load, provider timeouts and cancellation under staging ECS.
  Review resource isolation for hostile compressed PDFs before public rollout,
  including whether parsing should move out of the web process.
- No live AI charges or real documents are needed for the CI suites. The
  browser fixture exercises actual video encoding with synthetic audio; it
  does not prove OCR, provider voice, or maths accuracy.

## Claude first, OpenAI as the backup
- When `AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY` is set, Claude writes the Tutor's
  answers. `AMARIS_MATH_TUTOR_CLAUDE_MODEL` (Claude Sonnet 5.6) answers typed
  questions and topic explanations. `AMARIS_MATH_TUTOR_CLAUDE_EXPERT_MODEL`
  (Claude Opus 5.6) answers Grade 12 and NC(V) Level 4 questions, reads
  uploaded photos and PDFs, and writes full topic lessons.
- If Claude returns an error, runs out of time or gives an incomplete answer,
  the same request goes to `AMARIS_MATH_TUTOR_MODEL` at OpenAI. Both answers
  pass the same checks. A request that Claude declines for safety is not passed
  on; the student is asked for a clearer question.
- Speech always uses OpenAI, so narration needs `AMARIS_MATH_TUTOR_API_KEY`.
- Keep the Claude key in AWS Secrets Manager with a monthly spending limit in
  the Claude Console. Without a Claude key, the Tutor uses OpenAI alone.
- Claude Opus 5.6 needs 30-day data retention at Anthropic. Include this in the
  school's review of how student work is processed.

## Private AWS vault update
- This section supersedes the earlier browser-only recording/retention notes.
  Originals and successfully generated lessons now use the private AWS bucket
  configured by `AMARIS_MATH_TUTOR_S3_BUCKET` and `AMARIS_MATH_TUTOR_S3_REGION`.
  The browser sends same-origin 5 MiB multipart chunks. Verify the real ECS
  role can upload, list parts, abort, and read the exact restricted prefix.
  Keep S3 Block Public Access enabled, enforce TLS and principal/prefix scoping,
  and configure an incomplete-multipart lifecycle rule restricted to the
  tutor prefix. No browser S3 CORS exception or signed read URLs are required.
- Every written answer is saved with its question in the same bucket, under the
  student's own folder, as `<id>.answer.json`. It records the grade, topic,
  uploaded file and pages, the answer and the model that wrote it. If the save
  fails, the student still gets the answer, the response says `saved: false`
  and the failure is logged without student work.
- Each asset is associated to its verified owner. The folder view shows the
  owner's account details privately and groups materials by grade and topic.
  S3 keys use an opaque student ID, grade, hashed topic and opaque asset ID.
  Do not grant Data API access to the private vault table.
- Private playback requires the same signed-in paid account on every request
  and streams bytes with no shared caching. There is no share or video download
  button, and the player shows an owner watermark. Browser capture, recording
  and a user saving playable bytes with other tools cannot be prevented by
  these controls. New videos are retained in S3 and the player does not
  expose a direct S3 link. Students can retrieve their own original documents.
- Confirm privacy with sign-out, a different paid account, seeking and
  revocation checks before release. Verify retention, support deletion, stale
  incomplete-upload metadata cleanup, ECS/ALB capacity and backup restore.
  Nothing here enables or provisions AWS resources automatically.
- Outside the AI vault: homework already uses an AWS S3 primary and optional
  Supabase backup when configured. New requested-video supporting attachments
  switch to the separate private AWS path when
  `AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS=true` and the scoped
  `AMARIS_VIDEO_REQUEST_DOCUMENTS_S3_BUCKET` is set and verified. Existing
  attachments are not automatically moved. First use
  `python manage.py copy_student_request_uploads_to_aws` for a count. After
  explicit migration approval, the bounded `--apply --limit N` path verifies
  size and SHA-256 before changing each pointer and retains the original
  copy. Reconcile fixture reads and locks before a real migration.


## Daily lesson allowance
A verified student can start at most five new narrated video lessons each
South African day. A slot is reserved in PostgreSQL before narration. A retry
of that same attempt during its 30-minute session does not use another slot;
a deliberately new recording does. Saved playback and typed maths solutions
do not use this video allowance. Starting an attempt uses its slot even if
the tab is later closed. The database constraints and student row lock enforce
the cap across simultaneous requests, browsers, and ECS replicas without
depending on the rate-limit cache. HTTP 429 includes time remaining to the
next SAST midnight. The separate provider-protection rate limits still apply.
