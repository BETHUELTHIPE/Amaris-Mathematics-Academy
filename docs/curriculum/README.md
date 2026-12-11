# Amaris AI tutor: reviewed curriculum sources

This is a catalogue and a reproducible **private local download**, not a deployed retrieval service or permission to copy all available educational materials. No candidate includes student data. Do not put publisher binaries into the public repository or publish a mirror automatically.

| Programme | Coverage verified | Handling |
|---|---|---|
| CAPS Mathematics, grades 7–9 | Siyavula learner books, volumes A/B, English and Afrikaans | Copy branded CC BY-ND PDFs intact with attribution; exclude from the generative corpus. Grade/term/topic alignment comes from DBE's Senior Phase curriculum and approved original teaching material. |
| CAPS Mathematics, grades 10–12 | Siyavula English and Afrikaans learner editions plus teacher guides | The eight corpus candidates in this catalogue include the six unbranded CC BY EPUBs for these grades. Keep learner PDFs and teacher guides intact under CC BY-ND; never expose teacher guides during attempts. |
| CAPS Mathematical Literacy | Grades 10–12 are FET. Siyavula open learner book/teacher guide verified for grade 10 in English and Afrikaans. Grade 11–12 open textbooks granting adaptation for the paid service are not verified. | The two Grade 10 CC BY EPUBs are corpus candidates. Grade 11–12: use DBE objectives and original exercises while sourcing cleared editions. DBE Grade 12 Mind the Gap Mathematical Literacy is CC BY-NC-SA 3.0 and explicitly prohibits commercial use: link only. |
| CAPS papers and memos, 2015–2025 | All eleven linked Grade 12 main-sitting pages were opened and list Mathematics and Mathematical Literacy Papers 1 and 2 in English and Afrikaans and their corresponding memos. The national index lists several additional sittings and separate Grade 10–11 common-paper indexes. This verifies listings, not individual PDF retrieval. DBE points to provincial/other lower-grade resources. No complete Grade 7–11 matrix confirmed. | Link to exam authority only. DBE's published terms reserve copyright; paid-platform copying and AI ingestion are not enabled absent documented rights review/permission. Do not assume the original memo is present for every paper or translated language. |
| TVET NC(V) Mathematics and Mathematical Literacy, levels 2–4 | Official level-specific subject/assessment guidelines, DHET internal assessment guidelines and approved-title listings verified. DHET provides 2015 supplementary marking indexes, and South West Gauteng TVET College publishes partial sets including 2019 across levels 2–4. No verified full 2015–2025 paper/memo matrix or openly licensed NC(V) textbooks. | Link only unless individually cleared. Keep NC(V) separate from NATED, CAPS, and NASCA. Generate original questions against reviewed NC(V) learning outcomes instead of substituting CAPS books or inventing paper/memo citations. |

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
