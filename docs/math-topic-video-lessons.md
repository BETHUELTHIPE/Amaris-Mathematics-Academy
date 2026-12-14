# AI Tutor topic lessons: 15 minutes maximum

Students request a lesson for the exact curriculum, grade or NC(V) level, subject, language and topic. The server verifies that scope against the reviewed private S3 curriculum. It does not fall back to another curriculum, insert an unapproved example, or allocate a video slot when required evidence is unavailable.

- `lesson_kind: "teach"` uses the approved textbook and curriculum for the selected scope, without requiring exam papers. It covers a learning objective, concepts, worked examples, a practice question with a thinking pause, answer reveal and recap. It must work without an uploaded class activity.
- `lesson_kind: "exam_review"` retains the separate verified 2015–2025 question/memo mode and rejects missing or mismatched papers. Existing requests without a mode remain exam-review requests.

The whiteboard reveals the current step only. Source identifiers and examination years are not drawn from scene metadata. Rather than padding every scene or speeding up narration, the renderer measures each clip and adds short reading pauses. The planned timeline and encoded output must both be at most **900 seconds**. The API returns `max_duration_seconds` immediately; actual `duration_seconds` is only reported after verified publication. Legacy rows can have a null measured duration. The database rejects newly measured durations outside the allowed limit.

Both modes use the existing paid-student permission, queue, daily video quota and owner-only watch route. No live provider calls, feature activation, S3 upload, ECS service change or student data is needed for isolated tests. Before release, verify actual approved curriculum and excerpts for each offered topic, real voice and mathematical relevance, and a signed-in student browser run on the paired frontend and backend. The teach request still needs the student-facing control wired to this endpoint.

