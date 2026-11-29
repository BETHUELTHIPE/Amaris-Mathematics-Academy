# Three private storage buckets

| Owner | AWS staging | Production |
| --- | --- | --- |
| Students | `amaris-staging-students` | `Amaris Mathematics Academy` |
| Tutors | `amaris-tutor-files` | `amaris-tutor-files` |
| Django Admin | `amaris-staging-admin` | `amaris-cms-files` |

Structured records remain in protected Supabase PostgreSQL, linked to file keys.
Tutor applications and all six document categories, leave/resignation PDFs and
tutor-uploaded video source/thumbnail/captions belong in the tutor bucket.
Admin branding, course assets, Admin-uploaded media and performance PDFs belong
in the Admin bucket. Ownership, rather than the dashboard used, determines the
bucket: a tutor using Django Admin still uploads into the tutor bucket.

Configure the existing services and workers with server-only S3 credentials
from the matching Supabase project. Production uses:

```
SUPABASE_S3_ADMIN_BUCKET=amaris-cms-files
SUPABASE_S3_TUTOR_BUCKET=amaris-tutor-files
SUPABASE_S3_STUDENT_BUCKET=Amaris Mathematics Academy
SUPABASE_S3_REQUIRED=true
```

AWS staging uses:

```
SUPABASE_S3_ENDPOINT_URL=https://atyhhjwwxgzeurnwayay.storage.supabase.co/storage/v1/s3
SUPABASE_S3_REGION=eu-west-1
SUPABASE_S3_ADMIN_BUCKET=amaris-staging-admin
SUPABASE_S3_TUTOR_BUCKET=amaris-tutor-files
SUPABASE_S3_STUDENT_BUCKET=amaris-staging-students
SUPABASE_S3_REQUIRED=true
```

The S3 endpoint determines which role buckets Django accepts. Set the tutor
and admin buckets to private and let Django authorize downloads. Provision
buckets through the Supabase dashboard or Storage API. Keep S3 credentials on
the server.

Migration 0028 changes only Django state, with no database operations or file
moves. Existing Admin media keys and the legacy CMS prefix remain readable.
New tutor media gets server-generated `videos/tutor-uploads/` keys; student
storage is unchanged. Admin report PDFs explicitly use `admin_private`.
Development private forms/reports have no public media URL.

On 29 November 2026, Supabase reported all three role buckets as private in
both projects. Live end-to-end acceptance of the new routing is pending.

The staging audit found six referenced application documents in the staging
Admin bucket and zero in the tutor bucket. Before switching staging routing,
copy the referenced objects via the Storage API to the tutor bucket under
their recorded `storage_path`, verify the bytes and authenticated downloads,
and retain the originals through rollout. The production audit found zero
tutor application document records. Inventory other legacy tutor file types
on the target environment before switching their routing.
