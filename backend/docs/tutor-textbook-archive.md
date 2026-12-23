# Tutor Library: Siyavula learner editions

The approved Tutor Library includes the 28 unchanged learner editions already stored by the Stockholm archive (20 PDFs, 8 EPUBs). The approved-tutor API exposes metadata only. Downloads accept a UUID from the fixed archive and verify the private object's checksum before issuing a five-minute URL. Linked objects are read-only; ordinary tutor uploads still use their existing controls.

The section appears only when Django uses the verified Stockholm staging Academy media bucket and region. Production, Student Library, teacher guides, exam-paper rights, database, and public bucket access are unchanged. Before any ECS rollout, confirm the staged web task role can read the exact archive prefix, live API/frontend pair supports the contract, and signed-in tutor plus signed-out browser acceptance passes. Do not broaden bucket permissions as a workaround.
