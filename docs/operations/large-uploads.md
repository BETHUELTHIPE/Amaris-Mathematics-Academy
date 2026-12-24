# Large uploads

Every upload form accepts files of up to 1 GB: video requests, tutor applications, homework, the
tutor Library, and the Library, course resource and announcement pages in the admin. AI Tutor files
have the same limit but use their own storage route (`docs/paid-math-tutor.md`). Lesson videos already
allowed 4 GB.

How it works (`backend/content/services/direct_uploads.py`):

1. The page asks the website to start an upload. Only signed-in people can.
2. The browser sends the file to the private media bucket in 8 MB parts and retries any part that fails.
3. The website joins the parts, checks the content and records its SHA-256.
4. The form is sent with the upload's id instead of the file.

A new object carries the tag `amaris-upload=unclaimed`, which is removed when a form is saved. S3 deletes
objects that still have the tag after two days, and unfinished uploads after two days.

## Turning it on

1. Update the `amaris-staging-course-media` stack from `deploy/aws/course-media/staging.yml`. Without its
   lifecycle rules, abandoned files stay and cost money. The website's task role needs the four extra
   permissions listed there, on `academy-media/uploads/*`.
2. Check that the bucket's CORS rule names the website's address.
3. Set `AMARIS_DIRECT_UPLOADS_ENABLED=true` on the backend.

While it is off, forms still accept small files at the old limits and say that large uploads are
unavailable.

## Limits against misuse

| Setting | Default |
| --- | --- |
| `AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_GB` | 12 |
| `AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_FILES` | 60 |
| `AMARIS_DIRECT_UPLOAD_SITE_DAILY_GB` | 100 |

Files are not scanned for viruses. Homework sent this way is not copied to Supabase, which does not
accept files this large; the versioned AWS bucket is its only store.
