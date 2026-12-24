# Live class recordings

Tutors teach from their own Zoom accounts, which the website cannot reach, so the tutor records the
class in Zoom and uploads the video. Zoom's free plan can record to a computer, not to a phone.

1. The student ticks an agreement to be recorded before booking. A learner under 18 needs a parent or
   guardian to agree. Without it the booking is refused while recording is on.
2. The tutor's confirmation email asks them to record. To make Zoom start by itself, a tutor can turn on
   **Settings > Recording > Automatic recording > On the local computer** at zoom.us.
3. After the class the tutor opens their dashboard and uploads the MP4 under that booking. The browser sends
   it straight to private S3.
4. A tutor whose class has no video is emailed 15 minutes, 24 hours and 72 hours after it ends.
5. The student watches from the booking page and the tutor from the dashboard. Super admins see every video
   under **Class recordings**, and classes without one with the booking filter "Class ended without a video".

A tutor can remove a wrong video. That hides it from the student; super admins can still open it.

## Storage

Private bucket in Stockholm, folder `live-class-recordings/<year>/<month>/<booking reference>/`. Files are
encrypted, use Standard-Infrequent Access, and an S3 lifecycle rule deletes them after 365 days.
Watching gives a link that works for four hours.

If a student or parent asks for a video to be deleted sooner, open it under **Class recordings**, copy its
"S3 file" name and delete that file in the AWS console. The website itself has no permission to delete.

## Turning it on

| Setting | Where | Value |
| --- | --- | --- |
| `AMARIS_LIVE_CLASS_RECORDING_S3_BUCKET` | website and worker | the private bucket |
| `AMARIS_LIVE_CLASS_RECORDING_KEEP_DAYS` | website and worker | `365`, the same as the lifecycle rule |
| `AMARIS_LIVE_CLASS_RECORDING_ENABLED` | website and worker | `true` |

The task roles of the website need `s3:PutObject` and `s3:GetObject` on `live-class-recordings/*`, and the
bucket's CORS rule must allow `PUT` from the website's address with the headers `Content-Type`,
`If-None-Match`, `x-amz-server-side-encryption` and `x-amz-storage-class`. Apply migration 0056 first.
