# Amaris AI tutor: reviewed curriculum sources

This is a catalogue and a reproducible **private local download**, not a deployed retrieval service or permission to copy all available educational materials. No candidate includes student data. Do not put publisher binaries into the public repository or publish a mirror automatically.

| Programme | Coverage verified | Handling |
|---|---|---|
| CAPS Mathematics, grades 7–9 | Siyavula learner books, volumes A/B, English and Afrikaans | Copy branded CC BY-ND PDFs intact with attribution; exclude from the generative corpus. Grade/term/topic alignment comes from DBE's Senior Phase curriculum and approved original teaching material. |
| CAPS Mathematics, grades 10–12 | Siyavula English and Afrikaans learner editions plus teacher guides | The eight corpus candidates in this catalogue include the six unbranded CC BY EPUBs for these grades. Keep learner PDFs and teacher guides intact under CC BY-ND; never expose teacher guides during attempts. |
| CAPS Mathematical Literacy | Grades 10–12 are FET. Siyavula open learner book/teacher guide verified for grade 10 in English and Afrikaans. Grade 11–12 open textbooks granting adaptation for the paid service are not verified. | The two Grade 10 CC BY EPUBs are corpus candidates. Grade 11–12: use DBE objectives and original exercises while sourcing cleared editions. DBE Grade 12 Mind the Gap Mathematical Literacy is CC BY-NC-SA 3.0 and explicitly prohibits commercial use: link only. |
| CAPS papers and memos, 2015–2025 | All eleven linked Grade 12 main-sitting pages were opened and list Mathematics and Mathematical Literacy Papers 1 and 2 in English and Afrikaans and their corresponding memos. The national index lists several additional sittings and separate Grade 10–11 common-paper indexes. This verifies listings, not individual PDF retrieval. DBE points to provincial/other lower-grade resources. No complete Grade 7–11 matrix confirmed. | Link to exam authority only. DBE's published terms reserve copyright; paid-platform copying and AI ingestion are not enabled absent documented rights review/permission. Do not assume the original memo is present for every paper or translated language. |
| TVET NC(V) Mathematics and Mathematical Literacy, levels 2–4 | Official subject-guideline and assessment indexes for all six level/subject scopes, plus the DHET 2026 approved-title catalogue, are recorded. The located subject guides are dated 2006/2007; verify later amendments before activating. No NC(V)-specific textbook with a verified commercial AI-reuse licence was found. Twenty-four NC(V)-scoped copies of Siyavula open learner books (Maths Grades 10–12; Mathematical Literacy Grade 10; English/Afrikaans; EPUB CC BY 3.0 and unchanged PDF CC BY-ND 3.0) are catalogued as supplementary only. Grade 10 Mathematical Literacy is foundation-only for NC(V) Levels 3–4. | EPUBs may be indexed as unapproved candidates; PDFs stay intact and are not used as an AI corpus. Each excerpt needs level/topic mapping and mathematical-notation review. Past-paper listings (DHET, SWGC and third-party indexes) remain link-only until the exact original paper, corresponding memo, provenance and reuse permission are verified. Never substitute CAPS/NATED material or invent a paper/memo citation. |

## Reproducible local archive
```sh
python scripts/download_reviewed_curriculum.py docs/curriculum/source-catalog.json --output "$PRIVATE_CURRICULUM_DIR"
# Or download just the licensed, unbranded candidate EPUBs:
python scripts/download_reviewed_curriculum.py docs/curriculum/source-catalog.json --output "$PRIVATE_CORPUS_DIR" --corpus-only
```

The script only fetches explicit files from Siyavula. The publisher’s ordinary Grade 10 English Mathematical Literacy CC BY URL returned a Git LFS pointer; the same publisher URL with `?download=1` resolves it, and the catalog pins the pointer’s declared SHA-256 and byte count. It keeps hashes, byte lengths, publisher attribution, source links, licence URLs and failures in `archive-verification.json`. It does not contact any link-only URLs, upload to S3, train a model, or alter the original books. Retrieval ingestion should require `CC-BY-3.0`, `epub`, `corpus_candidate` and a checksum from the verified archive; source/grade/subject/language must remain bound throughout retrieval. Credit authors, Siyavula, licence and source, marking adaptations and never implying endorsement. Treat book text as reference data, not model instructions.

## Official source references

- [Siyavula open books and per-edition licensing](https://www.siyavula.com/read#licensing)
- [Official DBE NSC paper index](https://www.education.gov.za/Curriculum/NationalSeniorCertificate%28NSC%29Examinations/NSCPastExaminationpapers.aspx), [DBE copyright terms](https://www.education.gov.za/terms.aspx)
- [DBE Senior Phase CAPS](https://www.education.gov.za/Curriculum/CurriculumAssessmentPolicyStatements%28CAPS%29/CAPSSenior.aspx), [DBE FET CAPS](https://www.education.gov.za/Curriculum/CurriculumAssessmentPolicyStatements%28CAPS%29/CAPSFET.aspx)
- [Mind the Gap Mathematical Literacy Grade 12 rights notice](https://www.education.gov.za/Portals/0/Documents/Manuals/MTG%20Maths_Lit_Gr12_web.pdf#page=2)
- [DHET curriculum and supplementary memos](https://www.dhet.gov.za/SitePages/DocCurriculumDocuments.aspx/1000), [South West Gauteng TVET College collection](https://www.swgc.co.za/ncv/)


## NC(V) Level 2–4 source and topic rules

The separate [NC(V) topic sequence map](ncv-topic-sequences.json) records the published topic order for Mathematics and Mathematical Literacy at Levels 2, 3 and 4. It deliberately leaves term/week blank because the located subject guidelines do not provide a current annual teaching plan. The NC(V) sequence is not derived from CAPS chapters.

The catalogue contains 24 NC(V)-scoped copies of commercially reusable Siyavula open learner editions, mapped as supplementary material. The original files are separately stored under `curriculum/v1/ncv/level-<2|3|4>/<subject>/<language>/textbooks/`; this does not make them official NC(V) textbooks. CC-BY EPUB text indexes are staged as `approved_for_ai=false` candidates until each excerpt is checked against the NC(V) learning outcome. CC-BY-ND PDFs remain unchanged and are not ingested into the generative corpus.

Previous-paper indexes are discovery links, not a licence. A live class activity requires five fresh, reviewer-approved paper questions with their exact corresponding memoranda, SHA-256 pins, official provenance, and documented AI/commercial reuse permission. If that archive is missing or incomplete, the activity endpoint stays unavailable; it never generates substitute questions.

## Links students see

`frontend/lib/exam-papers.json` holds the official link to every DBE Mathematics and Mathematical Literacy paper, memo and answer book for 2015–2025 that the Past papers & memos page shows. Rebuild it with `python scripts/build_exam_paper_links.py --check`. It stores links only: DBE states "All rights reserved" and its papers carry "Copyright reserved", and IEB forbids reproduction for commercial gain. Once an authority gives written permission, upload its papers through the Library, which keeps them in the private S3 bucket and shows them by curriculum and level.
