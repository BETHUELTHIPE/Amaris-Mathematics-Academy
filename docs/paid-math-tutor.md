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
- Type one question, attach handwriting or a photo (JPEG/PNG/WebP, 8 MiB), or
  choose a textbook, worksheet or exam PDF (up to 60 MiB). Select up to six
  pages per question. For PDFs over 12 MiB the browser extracts the selection
  locally; Django always validates and extracts the supplied PDF again. Only
  the selected pages are passed to the model. Images are resized and
  re-encoded without their original metadata. A larger scan that still exceeds
  12 MiB after extracting its pages needs fewer pages or a compressed copy.
- The written response uses LaTeX for typeset maths, and distinguishes
  clarification from a completed solution. It includes a final-answer check;
  this is an AI check, not an assurance of correctness or a symbolic proof.
- Optional lesson recording presents the same ordered explanations on a
  whiteboard with synthetic narration and downloadable captions. Video is
  generated in the student’s browser and downloaded locally, not posted to S3
  or shared. Browser recording support is required. Amaris doesn’t save the
  original file, transcript, or video as a permanent student record.
 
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
  60 solves/site/hour, 16 narration clips/student/hour, and 240/site/hour.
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
