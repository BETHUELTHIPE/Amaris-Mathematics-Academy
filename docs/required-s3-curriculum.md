# Required AI Tutor academic knowledge base (staging candidate)

Official CAPS and the applicable DBE Annual Teaching Plan, including amendments, determine the sequence. Textbooks explain the concepts; previous papers supply exam practice and paired official memoranda supply marking guidance. See https://www.education.gov.za/Curriculum/CurriculumAssessmentPolicyStatements/tabid/420/Default.aspx and https://www.education.gov.za/Examinations/NSCPastExaminationpapers/tabid/593/Default.aspx. Do not infer sequence from textbook chapter order or claim availability of every year.

Private curriculum bucket, separate from student assets:

    curriculum/v1/caps/grade-10/mathematics/en/manifest.json
    curriculum/v1/caps/grade-10/mathematics/en/policy/
    curriculum/v1/caps/grade-10/mathematics/en/topics/<topic-id>/textbook/
    curriculum/v1/caps/grade-10/mathematics/en/topics/<topic-id>/exam-paper/
    curriculum/v1/caps/grade-10/mathematics/en/topics/<topic-id>/memorandum/

NC(V) uses its own independent scopes:

    curriculum/v1/ncv/level-2/mathematics/en/manifest.json
    curriculum/v1/ncv/level-2/mathematical-literacy/en/manifest.json
    curriculum/v1/ncv/level-3/<subject>/en/manifest.json
    curriculum/v1/ncv/level-4/<subject>/en/manifest.json
    curriculum/v1/ncv/level-2/<subject>/en/topics/<topic-id>/activity-archive.json

Repeat for both subjects and supported languages. NC(V) Level 2, 3 and 4 are distinct programmes. The official topic order is in `docs/curriculum/ncv-topic-sequences.json`; it is not a CAPS annual teaching plan. Never use a CAPS or NATED manifest as an NC(V) fallback.

## Release contract
- Build a reviewed manifest per scope with schema_version=1, scope, academic_year, and topics in the approved ATP order. Each topic has id, title, optional aliases, sequence (1-based consecutive), term, week, references. Split repeated teaching blocks into distinct labels, rather than ambiguous aliases.
- References have id, kind, title, locator, rights, approved_for_ai=true, sha256 (original object bytes), object_key, and a bounded reviewed excerpt. Paper and memo share a pair_id. The test fixture shows the precise format; it is synthetic and must never be published as curriculum.
- The ingestion/review process must validate real object bytes, edition, rights, scope, page/section locator, ATP version and paper/memo correspondence before generating the manifest. The runtime validates the pinned manifest checksum, not the original source object bytes; ingestion and live inventory are separate pending work.
- Configure AMARIS_MATH_CURRICULUM_BUCKET and AMARIS_MATH_CURRICULUM_MANIFEST_HASHES (JSON scope-to-SHA256 mapping) on the staging task only. Use private encrypted/versioned storage, public access block, read-only narrowly scoped task permissions, separate restricted publishing role, and no student-controlled paths.
- No source, no answer: return 503 for missing, mismatched, unapproved or corrupt curriculum. Unsupported scopes must not silently use CAPS. No GPT call if the source gate fails. The returned references are retrieved context, not a guarantee that each one was cited by the model.
- NC(V) tutoring is enabled only when a separately pinned NC(V) manifest exists for the exact level, subject, language and topic. The current Siyavula NC(V)-scoped entries are supplementary; their CC-BY EPUB indexes remain unapproved candidates until each excerpt is mapped and reviewed. CC-BY-ND PDFs are intact-copy references only.
- NC(V) class activities require five fresh, exact question/memorandum pairs with provenance, rights approval and immutable checksums. Third-party indexes do not authorize copying. Missing paper archives return unavailable; there is no synthetic, CAPS or NATED fallback.
- The 15-minute hard ceiling applies to every NC(V) teaching and correction video as well as CAPS/IEB.

## Acceptance gates
Run unit tests, existing Django tests, paid and unpaid student isolation, all source scopes and ATP order against reviewed documents, past exam paper/memo match, photo and PDF workflows, activities and marking, corrections and private playback, and test missing S3 permissions, hashes and objects. Run in AWS ECS staging only after review; do not promote to production. Publicly accessible papers are not automatically cleared for copying or model ingestion: preserve link-only entries from PR #566 until rights are established. No live S3 mutation or deployment in this branch.
