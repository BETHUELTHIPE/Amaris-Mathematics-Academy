# CAPS practice expansion

These are original, short formative practice items with independently checkable
integer results. They are not official assessment questions or copied exam
memos, do not yet award method marks, and do not cover the whole curriculum.
Existing topics, stored worksheets and marks, daily limits, and NC(V) starter
choices are unchanged. The existing dashboard discovers topic names from the
grade-specific API; no database migration or frontend configuration is required.

| Subject | Grade | New exercise |
| --- | --- | --- |
| Mathematics | 7 | Perimeter of a rectangle |
| Mathematics | 8 | Pythagoras: find the hypotenuse |
| Mathematics | 9 | Straight-line gradient from two points |
| Mathematics | 10 | Exponent division rule |
| Mathematics | 11 | Two-year compound growth |
| Mathematics | 12 | Differentiate and evaluate at a point |
| Mathematical Literacy | 10 | Unit prices in rand |
| Mathematical Literacy | 11 | Painted area after subtracting an unpainted panel |
| Mathematical Literacy | 12 | Interpret map scale and convert from centimetres to kilometres |

Curriculum references (used for topic selection, not question text):

- [DBE CAPS Senior Phase Mathematics](https://www.education.gov.za/Portals/0/CD/National%20Curriculum%20Statements%20and%20Vocational/CAPS%20SP%20%20MATHEMATICS%20GR%207-9.pdf)
- [DBE CAPS FET Mathematics](https://www.education.gov.za/Portals/0/CD/National%20Curriculum%20Statements%20and%20Vocational/CAPS%20FET%20_%20MATHEMATICS%20_%20GR%2010-12%20_%20Web_1133.pdf)
- [DBE CAPS FET Mathematical Literacy](https://www.education.gov.za/Portals/0/CD/National%20Curriculum%20Statements%20and%20Vocational/CAPS%20FET%20_%20MATHEMATICAL%20LITERACY%20_%20GR%2010-12%20_%20Web_DDA9.pdf)

Verification: the arithmetic test derives answers from visible questions, not
the production answer key. It covers 64 sets (320 questions) per topic. The
Django API test separately checks grade visibility, rejection for the wrong grade,
and that reversing the sign of a negative gradient produces only that question's
correction. It uses a synthetic transcription and does not call any AI service.

To reproduce the arithmetic test with no services, run
`python -m unittest content.test_math_activity_curriculum -v` from `backend`.
