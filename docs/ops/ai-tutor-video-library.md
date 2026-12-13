# AI Tutor private video library

Search filters the student's whole ready video library in Django before paging;
original uploads remain separate. Calendar filtering and display use
Africa/Johannesburg. Both freeform whiteboard and verified correction video
assets follow the same owner-only delete contract.

New videos use the dedicated `students/math-tutor/v1/lessons/` prefix;
student uploads keep their existing layout. Older video keys are still read
without rewriting or moving them; the new staging IAM grant cannot delete them.
Any future legacy move must be separately reviewed and must preserve originals.

Deletion needs a signed-in verified paid student and a same-origin request.
Django fixes the S3 key from the owner-scoped row, removes the current object,
then marks that row deleted. Retrying a confirmed delete does not repeat the
storage request. Deleted assets cannot be played, finalized, or uploaded again
using the old generation. The original upload, marks, and daily quota remain.
New generation, if requested, uses a new slot. In a versioned bucket, an ordinary
delete adds a marker. Retention of older encrypted versions follows the bucket's
existing policy; this API does not grant or use DeleteObjectVersion.

## AWS acceptance before rollout

- Rehearse the additive asset-status migration against the target database.
- Verify only the running classroom web task identity can delete its intended
  private video prefix through the established regional S3 endpoint, with no
  change to bucket visibility and no permission to delete S3 versions. The
  application also checks asset ownership and type independently.
- Use disposable synthetic accounts and a real staging S3 object. Verify
  watch/seek, search from beyond the first page, cancel, denial to a peer, owner
  deletion, status refresh, stable quota and original upload access. Verify storage
  denial does not hide a still-existing video, and clean up test objects.
- Keep this rollout subject to the existing AI Tutor release gates. The isolated
  GitHub Actions workflow uses an S3 emulator and test provider only.
