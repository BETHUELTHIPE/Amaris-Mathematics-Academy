# Private AWS staging Announcement media access

## Verified staging state
- The academy S3 media bucket in Stockholm is encrypted with SSE-S3, versioned, has all S3 public access blocks enabled, and has no public bucket policy.
- The Organizations diagnostic must supply the request context. With `aws:RequestedRegion=eu-north-1` and HTTPS, Organizations allowed the actions and the staging website role's identity policy was the missing grant. An earlier simulation without that context incorrectly attributed the result to an Organizations deny.
- The named inline policy `AmarisStagingAnnouncementReadWrite` is attached only to the current staging website ECS **task role**, not its execution role. It grants HTTPS `s3:GetObject` and `s3:PutObject` only beneath `marketing/announcements/*` in the private **staging** academy media bucket. It grants no public ACL, delete, bucket administration, neighboring paths, or production access.
- The deployment automation checked a simulated proposed policy first, read back the attached policy, and checked positive and negative scopes after application. It did not change the S3 bucket, AWS Organizations policies, or the running website.

Evidence: [region-aware policy diagnostic](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48654883802/job/149539851728), [exact grant and verified negative controls](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48655130622/job/149540728780), [isolated real storage and playback canary](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48655511603).

## Before a live Announcement rollout
- The existing deployed Django Announcements code does not yet select this AWS storage path. Its currently verified candidate uses a disposable TLS/SigV4 storage fixture and the older CMS adapter.
- Keep the bucket private. Wire the staging announcement adapter to use the task identity (no static keys), retain access to legitimate existing announcement media, and verify a disposable Django Admin upload, public signed image/PDF/video playback, HTTP 206 seeking, unsigned denial, expiry and withdrawal on the released app.
- Reconcile the narrow inline grant into the approved staging IAM IaC on the next managed infrastructure update. Do not remove existing policies or change other grants when reconciling it.
