# AI Tutor staging storage configuration

ECS staging reuses its existing private student S3 bucket. The AI Tutor uses
its already-approved `students/math-tutor/v1/` object scope. This does not add
a public bucket, change encryption, or alter the running ECS web service.

## Staging deployment input

Use the Standard non-secret Parameter Store value
`/amaris/staging/math-tutor/s3-bucket` in `eu-north-1`. This value is valid only
if the staging configuration workflow's readback succeeds. Validate it against
the `AMARIS_HOMEWORK_S3_BUCKET` of the currently running staging web task
before a candidate is registered. If the parameter is not present or differs,
stop; do not guess the bucket or overwrite an existing value.

In the **candidate staging backend container** only, set
`AMARIS_MATH_TUTOR_S3_BUCKET` to that validated bucket name and
`AMARIS_MATH_TUTOR_S3_REGION=eu-north-1`. An approved release process can resolve
the parameter at deploy time and write the non-secret bucket name into the new
task definition. Do not grant a new AWS role permission merely to read it from
inside the container.

This is storage configuration only. It does not create, disclose, copy or bind
any OpenAI key. Do not put an API key into the bucket parameter or repository.
Do not enable the classroom or presence flags, change existing student storage,
pause existing jobs or deploy from this document. Before release, verify the
separately secured key and actual model calls with synthetic work, trusted
staging HTTPS, and role-scoped private upload and playback on the exact ECS
candidate. Presence remains disabled until the scheduled cleanup is verified.

## Verified dry-run

The [staging task preview](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48912259701/job/150430354573) reads the saved parameter and current web task, then tests the guard in `deploy/aws/math-tutor-stage/staging_storage.py`. It changed only the two intended environment entries on a copy of task revision `:49`, left all feature flags off, and neither registered nor deployed a task. Six tests cover correct and repeated use, wrong environment or bucket, conflicts, duplicates and feature flags. The copy is not itself a registrable ECS payload.
