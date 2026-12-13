# Required AI Tutor academic knowledge base (staging candidate)

Official CAPS and the applicable DBE Annual Teaching Plan, including amendments, determine the sequence. Textbooks explain the concepts; previous papers supply exam practice and paired official memoranda supply marking guidance. See https://www.education.gov.za/Curriculum/CurriculumAssessmentPolicyStatements/tabid/420/Default.aspx and https://www.education.gov.za/Examinations/NSCPastExaminationpapers/tabid/593/Default.aspx. Do not infer sequence from textbook chapter order or claim availability of every year.

Private curriculum bucket, separate from student assets:

    curriculum/v1/caps/grade-10/mathematics/en/manifest.json
    curriculum/v1/caps/grade-10/mathematics/en/policy/
    curriculum/v1/caps/grade-10/mathematics/en/topics/<topic-id>/textbook/
    curriculum/v1/caps/grade-10/mathematics/en/topics/<topic-id>/exam-paper/
    curriculum/v1/caps/grade-10/mathematics/en/topics/<topic-id>/memorandum/

Repeat by grade, subject and language. Grades 7–9 mathematics and grades 10–12 mathematics/mathematical literacy are the initial supported scopes. Other curricula need separately approved curriculum/level identifiers, not CAPS substitution.

## Release contract
- Build a reviewed manifest per scope with schema_version=1, scope, academic_year, and topics in the approved ATP order. Each topic has id, title, optional aliases, sequence (1-based consecutive), term, week, references. Split repeated teaching blocks into distinct labels, rather than ambiguous aliases.
- References have id, kind, title, locator, rights, approved_for_ai=true, sha256 (original object bytes), object_key, and a bounded reviewed excerpt. Paper and memo share a pair_id. The test fixture shows the precise format; it is synthetic and must never be published as curriculum.
- The ingestion/review process must validate real object bytes, edition, rights, scope, page/section locator, ATP version and paper/memo correspondence before generating the manifest. The runtime validates the pinned manifest checksum, not the original source object bytes; ingestion and live inventory are separate pending work.
- Configure AMARIS_MATH_CURRICULUM_BUCKET and AMARIS_MATH_CURRICULUM_MANIFEST_HASHES (JSON scope-to-SHA256 mapping) on the staging task only. Use private encrypted/versioned storage, public access block, read-only narrowly scoped task permissions, separate restricted publishing role, and no student-controlled paths.
- No source, no answer: return 503 for missing, mismatched, unapproved or corrupt curriculum. Unsupported scopes must not silently use CAPS. No GPT call if the source gate fails. The returned references are retrieved context, not a guarantee that each one was cited by the model.
- This candidate changes the interactive solver only. The activity bank, source-based rubrics, topic list UI, persistent source provenance for videos/PDFs, rights-cleared ingestion, and live staging rollout remain release gates.

## Acceptance gates
Run unit tests, existing Django tests, paid and unpaid student isolation, all source scopes and ATP order against reviewed documents, past exam paper/memo match, photo and PDF workflows, activities and marking, corrections and private playback, and test missing S3 permissions, hashes and objects. Run in AWS ECS staging only after review; do not promote to production. Publicly accessible papers are not automatically cleared for copying or model ingestion: preserve link-only entries from PR #566 until rights are established. No live S3 mutation or deployment in this branch.
