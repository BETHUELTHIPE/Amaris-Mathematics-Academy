# AI Classroom workflow and orchestration

The private dashboard reads durable activity milestones as soon as the web app records them.
Airflow independently reconciles the last 48 hours every 15 minutes when enabled and running:
the age of a monitoring interval is not student UI freshness. The audit is read-only and emits
aggregate counts only. A failure means that a trusted workflow invariant needs staff attention.
The DAG begins paused. It neither registers student presence, sends notifications, nor processes uploads.
Configure presence retention separately when deploying the optional presence monitor;
the workflow audit intentionally does not invoke that component or retain any session detail.

## Meaning of each step

1. Assigned: the existing worksheet start record.
2. Writing: the student's explicit acknowledgement, not a device inference.
3. Saved: an owner-only ready image is validated and bound immutably before marking.
   A server-recorded on-time receipt is eligible for one day of retries using that same photo.
4. Marked: a final score from the existing OCR and deterministic grading path. Uncertain
   OCR does not undo receipt, imply a mark, or release the original to another account.
5. Corrections: the student opened the corrections, with review holds still enforced.
6. Correction video: a ready private lesson linked to an actual correction token.
   Pending, unrelated and unsigned assets are not counted.
7. Completion: corrections have been opened for an on-time submitted activity. Passing
   the mastery threshold or producing an optional video is not required. On-time praise
   may be shown immediately after server-confirmed receipt.

Historical timestamps are not invented. A historical mark can still be corrected or reviewed,
but cannot claim a verified on-time receipt solely from when it was later marked.
