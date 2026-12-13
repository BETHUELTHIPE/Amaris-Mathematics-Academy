# AI Tutor isolated AWS acceptance and production gates

This is an acceptance plan, not a deployment. Keep both serving staging tasks and all production services unchanged until a separately approved cutover. Do not start scheduled sends, reuse a business queue, or move learner records into the isolated staging RDS database.

## Proven prerequisites

- Isolated Chromium accepts the browser workflow on mobile and desktop with a real queue/worker, FFmpeg and local SMTP. Its model and S3 adapters are fixtures.
- Both staging web tasks and the worker identity proved actual Amazon S3 reads, writes and SHA-256 verification for synthetic objects. Both web roles also completed a real encrypted multipart upload, verified exact bytes across a part boundary, and denied unsigned access. Exact synthetic versions were removed.
- Standalone ECS tasks proved TLS authentication to the dedicated private RDS database using each narrow execution role. This is not a browser acceptance or a verified staging learner-data cutover.
- The existing private staging registry contains the scanned images from [ARM64 publication](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/49109773031). Use immutable digests, not mutable tags:
  - API/worker: `sha256:852fbdbaf5e491b01eecf9501d301570e8efb339f05ff471ba7dcb62f995872e`
  - web: `sha256:782f04fb14399bad8bc1f6fe18c07e496be9c1bc84027b7836a7a3da14c8daba`

## Before an isolated ECS browser run

1. Keep the approved staging hosts only. Confirm scheduler reservations for the proposed app, worker, queue, mail capture and test overhead. The read-only preflight found no currently eligible host fits the combined 2,304 MiB reservation with a 512 MiB margin. Do not infer capacity from physical free memory or reduce live service availability without approval. Prefer an off-ECS browser driving an isolated private task if a revised placement check fits. Do not provision new paid hosts as a workaround.
2. Prepare the disposable acceptance runner so only a private tunnel can reach it. Use the staging task roles, restricted application credentials, private S3, organic AWS paths and test-only user IDs which are proved absent before seeding. Use dedicated queue endpoints and a non-forwarding SMTP capture accepting only the three exact fixture addresses. No staging/production real recipient addresses or queue reuse.
3. Verify the same protected provider project can actually process synthetic vision and exact-transcript narration. Metadata list access is not sufficient. A green mock-provider browser test does not discharge this gate. If a fallback model is considered, run the grade/topic quality tests and check costs and project restrictions before changing the configured model.
4. Verify mobile and desktop sign-in/paywall, handwriting and PDF selected-page marking, failed-topic retries, stage updates after reload, five-video quota, reviewed and relevant branded correction, actual S3 integrity and range playback, denial of other student/anonymous access, opt-in/revocation for guardian messages and exact delivered test letters. Call out browser screen-reader/mobile checks and any test doubles.
5. Capture the exact ECR digests and all run results. Clean the tasks, test database fixtures, S3 versions and mailbox. No production rollout until backups and restore, migration/rollback, isolation, provider and email delivery, protected deployment approval and at least the agreed capacity are demonstrably ready. A browser cannot guarantee stopping screen capture; describe actual private access controls instead.
