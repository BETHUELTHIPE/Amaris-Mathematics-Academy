# Maths Classroom combined release gate

**Scope:** Math Classroom only. This is a release verification branch, not a
deployment. The workflow pins the exact backend commit containing curricula,
handwriting/marking, safe uploads/playback, mark reviews, guardian, private
report preparation and the 30-day progress view.

## Disposable release checks

| Layer | Acceptance | Test conditions |
| --- | --- | --- |
| Django | System and migration drift checks, content regression, progress/recommendation reporting, verified guardian revocation, and official letterhead | PostgreSQL and Redis; report archive wire fixture; no email |
| Browser | NC(V) Level 4 on 390px and CAPS on 1,440px; paid gating, timed worksheet, grade, correction PDF, owner-only range playback, mark-review hold, progress, and guardian save/revoke | Actual Vinext and Django, disposable PostgreSQL/Redis and S3 emulator; synthetic sign-in, payment ledger, transcription and narration |
| Worksheet solve | Browser uploads a synthetic 3-page PDF and asks about page 2; only that page reaches the fixture solver and the two steps render | Private local archive; no OpenAI request or real learner record |
| Airflow | Import the version-pinned DAGs, check the SAST schedule contract and dry-run safeguards | Does not start or provision an AWS scheduler |

## Required before a live release

1. The latest authorized OpenAI canary returned `credit_balance_exhausted`
   for both vision solving and the replacement narrator. Retest a small
   synthetic example only after the API balance is restored; the current
   GitHub Actions secret is not proof of an ECS runtime secret or API credit.
2. Verify secure secret injection, the exact image and private media policy
   before authenticated ECS staging acceptance. The existing isolated S3
   staging role proof covers storage, not deployed Classroom playback.
3. Provide safe existing-host capacity for Airflow or get a separate host
   decision; do not provision extra capacity or suspend existing jobs without
   approval. Report generation is not delivery.
4. Implement and test authenticated guardian report access and controlled
   delivery before enabling reports to students, parents or administrators.
   Confirm recipient authorization at access and delivery, test revocation
   and ambiguous delivery retries, use a synthetic inbox, and do not email
   documents or marks directly. Keep both DAGs paused until ready.
5. The curriculum bank is formative practice, not a full curriculum,
   verified 2015–2025 archive, or method-marking engine. Keep exam copies and
   published textbooks out of the paid retrieval service unless use is
   authorized. Label real coverage before marketing the feature.
6. Verify the actual production services, TLS, rollback, database restore,
   monitoring and independent approval against the exact release. Do not
   promote an isolated passing run as live production evidence.

Previous OpenAI provider evidence:
[synthetic staging canary](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48892720627/job/150363181395).
