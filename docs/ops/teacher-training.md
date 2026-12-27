# Training for school teachers

`/teachers` (in the menu under Academy) explains the training, and `/teachers/register` opens a teacher account. A
teacher requests videos, books live sessions and uses the AI Tutor on the same pages, at the same prices and by the same
rules as a student. University students register at `/register`.

## How a teacher differs from a student

A teacher is a `StudentRecord` with `is_teacher` ticked. It is set once, when the record is made from the teacher form.

| | Student | Teacher |
| --- | --- | --- |
| Number | STU-2026-00001 | TCH-2026-00001 |
| Grade or level | Set once, moves up each January | Every class they teach, one tap to change |
| Courses | Own grade | Any grade |
| Parent or guardian | Required under 18 | Never asked, no progress reports |
| Admin register | Registered students | School teachers in training |

CAPS and IEB Grades 8 to 12, NC(V) Levels 2 to 4 and university are offered. The AI Tutor covers the first two groups
only, opens after a verified payment, and answers only from approved material.

- Nobody checks that a person who uses the teacher form is a teacher. The account shows no learner's details, and staff
  can untick **school teacher in training** in the admin.
- This is not the **teacher of a school account**, who follows a school's learners at `/school` (see
  [school accounts](school-accounts.md)). One person may be both, with one sign-in.
- Someone with a sign-in but no student record, such as that teacher, gives only the missing details.
- Emails to tutors and the tutor dashboard say when a booking is from a teacher.

## School, grades and subjects

The form asks for the school (from the list, or typed), every grade or level they teach, and their subjects.
They change these under Learning profile. The dashboard, AI Tutor, library and past papers show the classes as buttons,
and the one they tap is their `curriculum` and `academic_level`. `teaching_grades` and `teaching_subjects` hold the
words that staff read; `backend/content/teaching.py` checks them. The admin register and its Excel file list the school,
subjects and grades. A tutor sees the subjects and grades with a booking, and never the school's name; Amaris staff get
all three in the booking email.

## Release

Migration `0074` adds three columns with defaults and no table. The website and the jobs both need the new image.
`frontend/e2e/school_teachers.py` follows a made-up teacher in a browser.
