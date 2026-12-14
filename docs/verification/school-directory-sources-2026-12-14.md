# South African institution directory source verification

Checked 14 December 2026 for AWS ECS Stockholm staging. Research only: no database imports, AWS changes or public contact details included.

## DBE schools

- Official [DBE EMIS download index](https://www.education.gov.za/EMIS/EMISDownloads/tabid/466/Default.aspx) and [Q3 2025 national school master workbook](https://www.education.gov.za/LinkClick.aspx?fileticket=cF64WfdfGD0%3D&mid=14616&portalid=0&tabid=466). This remains the newest complete national school master workbook verified in the DBE index; separate 2026 no-fee school lists do not substitute for the full master workbook.
- Workbook SHA-256: `bd6f9588c4b1224e69a1e74841432276211f39aaf1e938145d968e7ed198f9bf`.
- `National` tab: 25,527 records, unique nonempty NatEmis; 22,779 public and 2,748 independent; 25,500 open and 27 pending-open. The workbook does not certify which schools use IEB. The ExamNo field does not identify exam body.

## TVET college and campus identifiers

- [Current DHET public TVET college roster](https://www.dhet.gov.za/regionaloffices/educational-institutions/technical-vocational-education-and-training-colleges-tvet-colleges.html) lists 50 parent colleges. Each parent matched uniquely against the publicly linked [DHET TVETMIS provider-code list dated 24 March 2023](https://dhetwebapps.dhet.gov.za/TECHNICA%20Documents/TVETMISProviderCodeList20230324.pdf); 49 after name normalization, plus a documented alias: the code register's Coastal KZN TVET College is the roster's Coastal TVET College (506). The [DHET master-list standard](https://www.dhet.gov.za/REGISTER%20OF%20INFORMATION%20STANDARDS%20%20POLICY/The%20Standard%20for%20the%20Publication%20of%20the%20Masterlist_15August2022.pdf) specifies TVETMIS provider code, not legacy EMIS, for TVET claims.
- The same 2023 register includes 289 numeric child provider codes and 11 further alphanumeric child provider codes; not all are necessarily current teaching campuses and the [DHET map](https://www.dhet.gov.za/SitePages/Map.aspx) estimates approximately 364 campuses. Do not treat these provider rows as current, or 364 as an exact denominator. DHET's [legacy HTML campus directory](https://www.dhet.gov.za/SitePages/InstTVET1.aspx) has older FET names/offices and does not close the gap. The original [DHET master workbook listing](https://www.dhet.gov.za/MasterLists/Masterlist%20for%20TVET%20Colleges/Masterlist%20for%20TVET%20Colleges.xlsx) was found, but workbook fetch errored/timed out. No newer public identifier-bearing campus register was verified.
- Current membership for the four Tshwane South campuses is corroborated by the [college's official campus list](https://tsc.edu.za/), [official programme/location list](https://www.tsc.edu.za/programmes) and [official Odi campus page stating there are four](https://tsc.edu.za/campuses/odi); identifiers come from [TVETMIS PDF page 3](https://dhetwebapps.dhet.gov.za/TECHNICA%20Documents/TVETMISProviderCodeList20230324.pdf#page=3):

| College parent code | Campus | TVETMIS provider code |
|---|---|---|
| 801 | Atteridgeville | 899990802 |
| 801 | Centurion | 899995843 |
| 801 | Odi | 899990888 |
| 801 | Pretoria West | 899995828 |

This is a corroborated set for one college, not a complete national campus directory.

## CET college identifiers

- The nine college names are corroborated by [Government Gazette 53766, Notice 6895](https://www.gov.za/sites/default/files/gcis_document/202512/53766gon6895.pdf) and [DHET 2024 PSET statistics, published May 2026, Table 6.5](https://www.dhet.gov.za/Information%20Systems%20Management%20Documents/Statistical%20Reports%20and%20Data/Reports/Statistics%20on%20Post-School%20Education%20and%20Training%20in%20South%20Africa%2C%202024.pdf#page=76): Eastern Cape, Free State, Gauteng, KwaZulu-Natal, Limpopo, Mpumalanga, Northern Cape, North West and Western Cape.
- [Gazette 43654, Notice 926](https://www.gov.za/documents/notices/continuing-education-and-training-act-list-community-learning-centres-and) publishes Community Learning Centre/satellite EMIS, not their nine parent college EMIS. Do not reuse centre or satellite codes as college claims. The [official DHET listed CET workbook](https://www.dhet.gov.za/MasterLists/MASTERLIST%20CET%20COLLEGES/ANNEXURE_B__Masterlist_Template_CET_Colleges_November_2023%5B1%5D.xlsm) returned HTTP 401 in direct retrieval. College-level numbers for all nine remain unverified; keep missing-code claims pending. The [DHET master-list standard](https://www.dhet.gov.za/REGISTER%20OF%20INFORMATION%20STANDARDS%20%20POLICY/The%20Standard%20for%20the%20Publication%20of%20the%20Masterlist_15August2022.pdf#page=6) specifies EMIS for CET identifiers.

## IEB review manifest (not an import roster)

- The [IEB's high-school list](https://www.ieb.co.za/schools/ieb-high-schools) publishes name, location and affiliation, but no EMIS. Official pagination `?comp-lv9iriom_page=1..24` yielded 238 distinct records, 227 marked South Africa and 11 marked South Africa (Online). Pages 25–30 empty. The [IEB homepage](https://www.ieb.co.za/) reports 260+ registered NSC schools for 2026; the public list must not be treated as complete. [IEB primary school initiative](https://www.ieb.co.za/schools/ieb-primary-schools) and ISC are distinct from this high-school NSC cross-check.
- Normalization: Unicode NFKD decomposition; retain letters and digits; lowercase. Use exact normalized name and same mapped province; candidates must be unique and OPEN independent DBE records. The strongest subset additionally has exact normalized locality equality with DBE Suburb, Town_City or Township_Village. No fuzzy/substring matches. Exclude online listings from physical campus matching. 131 unique province/name candidates, of which 81 have exact locality; 94 no exact name/province matches; 2 ambiguous. These are evidence for review, **not verified IEB-issued NatEmis mappings or permission for auto-labels**.
- Companion [IEB–DBE review candidates](ieb-dbe-review-candidates-2026-12-14.csv) contains only institution names, locality, province, country, IEB page and candidate codes. Review each matched school before granting a claim or setting the exam body. Missing or ambiguous rows remain unlabelled and must not create duplicate independent institutions.
