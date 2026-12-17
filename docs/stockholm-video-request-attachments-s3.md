# Stockholm staging: private video request attachments

This applies only to the files supplied by a student during video-request checkout.
Invoices and completed videos continue to use their current providers. No historical
files are copied or deleted. Existing pending requests keep the original copy and
continue using their original provider.

1. Configure an approved private bucket in eu-north-1, with public access blocked,
   and scope the web task role to the `video-request-documents/*` prefix. The
   existing expiry worker needs access to delete only that prefix. Keep the
   current permissions for legacy Supabase files. No browser CORS changes are
   needed: the web backend uploads to S3.
2. Configure `AMARIS_VIDEO_REQUEST_DOCUMENTS_S3_BUCKET` and
   `AMARIS_VIDEO_REQUEST_DOCUMENTS_S3_REGION` on the worker and web tasks. Ship
   this provider-aware release to the worker first. Keep
   `AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS_ENABLED` off until all expiry workers
   understand both formats.
3. Set `AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS_ENABLED=true` on staging web tasks.
   AWS errors are not retried against Supabase. With the flag enabled, the
   absence of a bucket causes document writes to fail closed. Requests without
   attachments do not depend on document storage.
4. Run a synthetic video request with a PDF through the student dashboard, stop
   before payment, compare the stored object bytes to the fixture, and verify
   unsigned S3 access is denied. Verify expiry removes it through the worker and
   repeat a legacy expiry test. In versioned buckets, a successful normal delete
   hides the current object; retention controls govern prior versions.
5. To suspend new AWS writes, switch the flag off. Keep the provider-aware worker
   and AWS storage configuration active so it can still process already-saved
   new-format attachments. Do not roll the worker back to one that only handles
   Supabase while any pending AWS attachments still need expiry cleanup.
