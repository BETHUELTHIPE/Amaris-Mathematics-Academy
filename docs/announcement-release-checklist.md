# Announcements release checklist

## Scope
- Django superusers draft, schedule, publish, edit, unpublish, and add PDF/image/video assets. Regular staff must not be able to edit these objects.
- The public feed is intentionally uncached so publication, expiry, and withdrawal are visible at the next fetch. A withdrawn/expired announcement cannot issue new storage links. An already-issued private signed URL can remain usable until it expires; newly signed links are capped at 120 seconds and never extend beyond the notice's expiry.
- Public media is delivered through Django's anonymous, visibility-gated redirect, never by making the bucket public. Admin rejects new uploads if private CMS storage isn't configured. A public HTTPS YouTube link can be published as a link; a YouTube Studio page is not public video playback.

## Evidence and limits
- [Current AWS staging read-only page/API](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48645085223/job/149504851969): HTTP 200, no public notices or attachments.
- [ECS task configuration read-back](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48645201800/job/149505271550) and [bucket metadata in the exact Supabase staging project](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48645883729/job/149507753971): the current task does not declare the required endpoint/buckets, and the expected CMS and student buckets were not found under their current expected names. Do not reuse the private tutor bucket.
- [Isolated Django and Chromium suite](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48647223205) uses PostgreSQL, Valkey, real Django Admin, a disposable TLS/SigV4 S3 fixture, and synthetic PDF/image/WebM objects only. It cannot prove the live provider's credentials, permissions, or infrastructure. Do not promote based on isolation alone.

## Staging gate before any production request
1. Confirm the intended private CMS backing store and confirm production/staging isolation. The current application adapter expects the Supabase-compatible HTTPS S3 settings and both private CMS/student bucket mappings; adopting a different provider must be tested as a separate adapter change. Keep keys in the authorized deployment secret store. Do not store keys in app logs, GitHub Variables, or plain task environment fields.
2. Build immutable frontend/backend artifacts and verify staging database target and media injection; do not use a fallback filesystem for media.
3. With an approved disposable staging admin and synthetic notice: test draft invisibility, real storage upload, publication, public site display, signed PDF and image byte verification, browser video playback and HTTP 206 seeking, expiry and unpublish. Verify unsigned object and unauthorized editor denial. Clean up only documented disposable rows and objects.
4. Verify user-visible recovery on provider outage and existing release protections and rollback. No production deployment or real content publication is authorized by the test candidate.
