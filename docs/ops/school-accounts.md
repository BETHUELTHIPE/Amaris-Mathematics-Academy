# School accounts

A school asks for an account at `/schools`, manages it at `/school`, and sees a learner's progress only after that
learner agrees. Code: `backend/content/services/school_accounts.py` (the rules) and `school_account_views.py`.

## Approving a school

1. Super admins get an email when a school asks. Open **School accounts** in the Amaris admin.
2. Telephone the school on a number you found yourself, not only the one in the request. Check that the person works
   there and may act for the school.
3. Tick the school and choose **Approve**. The person becomes its manager and gets an email.
4. **Refuse a request, or stop an open account** closes the school's view at once. Learners keep their own accounts.

## What each person can do

| Person | Sees | Changes |
| --- | --- | --- |
| Manager | Learners who agreed, and the names on the school's list | Learners, teachers, the join link |
| Teacher | Learners who agreed, in the teacher's grades | Nothing |
| Learner | The schools that ask, in their learning profile | Agrees, or stops at any time |

Schools never see payments, messages, cell numbers, or an email address that they did not type themselves.
A school adds learners with an Excel file, its join link, or a pasted list of up to 500 lines. Learners on a pasted list are not
emailed; they are asked on their dashboard. For learners under 18 the school states that it has a parent's permission,
and the learner is told to ask a parent first.

## Uploading learners in Excel

Code: `backend/content/services/school_uploads.py`. A manager uploads one `.xlsx` or `.csv` file of up to 2,000 learners:
first name, surname, email, curriculum (CAPS, IEB or NCV), grade or level, and class. A sheet named "Grade 10 CAPS" may
leave out the last details. The sheet we give out has the school's
name in its first column. That column is never read: learners join the school that uploads the file. One fault saves nothing, and each fault is named with its row.

- Each learner gets a student number at once. It becomes their number when they register. The number skips ahead if they
  never do, and no other student gets it.
- The job `deliver_school_emails` emails each learner their number, their sign-in address and a private link that works
  for 30 days. No password is ever emailed. Only a hash of the link is stored.
- With the link the learner chooses a password. That moment makes their Supabase sign-in, and the website asks for the
  details the school did not give. The school still sees no progress until the learner agrees on their dashboard.
- A learner who already has an account is told to sign in as before. Their password is never changed.
- The list shows whether each email went out. **Send again** makes a new link and stops the old one, up to 5 times.
- Uploading a corrected file changes the details and emails only new learners.

| Setting | Where | Meaning |
| --- | --- | --- |
| `SUPABASE_SECRET_KEY` | Website backend only | Makes sign-ins. Without it the upload is hidden. Never give it to the frontend. |
| `AMARIS_SCHOOL_EMAILS_PER_DAY` | Jobs | 300 unless set. Gmail allows about 500 a day for the whole website. |

## Tutors for each school

Code: `backend/content/services/school_tutors.py`. Every five minutes the job `assign_school_tutors` gives each grade of
each approved school one tutor for every 40 learners on its list (41 learners get two). A learner who agreed counts in
their own grade, or in the school's when their own is not a school grade, such as University. CAPS, IEB and NC(V) count
separately.

- Only tutors in the register who work here now can be chosen, and only for a grade that the academy gave them under
  **Tutor teaching scopes** in the admin. Pick the tutor and tick every grade they may teach.
  A tutor without a grade there is never chosen. To stop a grade, open its entry and untick "Active".
- Tutors with the fewest places are chosen first. One tutor may serve several schools and grades.
- A tutor who leaves is replaced at the next run. When learners leave, extra tutors are taken away.
- The managers of the school get one email with the whole list, and at most one a day when it changes. The list is also
  at `/school/tutors`. Schools see a tutor's name and number, never an email address or cell number.
- **School accounts** in the admin shows how many tutors each grade has and how many it needs.
- The number 40 is **Learners for each tutor of a school** under **Site settings**.

## Release

Migration `0071` only adds tables, `0072` only adds columns to one of them, and
`0073` adds the tutors of schools and one site setting. The website and the jobs both need the
new image.
`frontend/e2e/school_accounts.py` tests the whole journey in a browser with made-up people.
