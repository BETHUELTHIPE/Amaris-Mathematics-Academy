# Student learning profile release gates

The verified student profile binds one curriculum and exact level. Registration
uses the selected pair; students with older or Google accounts lacking a valid
pair can choose once after verifying their email. The first verified declaration
is saved atomically in Django, not consulted dynamically from editable Auth
metadata. An authorized administrator can correct the pair in Django Admin.
A profile limits scope; it never replaces verified payment or enrollment.

- CAPS and IEB: Grades 8–12 for new students (Grade 7 stays valid for those who have it). NC(V): Levels 2–4. Separate non-school tracks
  remain available; they get no school material from those choices.
- The private Library, inline preview, download, enrolled courses, playback,
  resume, progress and course checkout all use the saved scope. A public
  catalogue advertises our offerings; it does not grant lesson access.
- Source shortcuts are restricted to verified exact-grade sources and are
  public at the publisher. Do not republish or infer missing material for IEB
  or NC(V). Existing invoices, custom tutoring bookings and payment history
  stay associated with the owner; this change does not change payment records.
- An out-of-scope request receives no private file URL. Published but
  unclassified Library files stay available to staff/tutors, not student
  accounts; classify them using content owner evidence. A multi-grade course
  needs an explicit single-grade edition or curriculum mapping before listing
  it to students. Never guess a student's curriculum from a grade alone.

Before deploying: reconcile the candidate with both currently running Stockholm
image SHAs and the existing migration graph. Review which legacy Library files
need classification and flag any historically purchased course now outside its
student's scope before cutover. Keep a tested previous image pair and compatible
schema. Verify synthetic accounts for CAPS Grade 10, IEB Grade 10 and NC(V)
Level 3 on both staging replicas before wider availability.

This change covers the Academy registration and Library/course stack. The AI
Tutor release candidate and the institution enrollment pilot have separate
authorization and release gates; verify their adapters independently.

## Schools and the new school year

- `School` holds the schools and TVET colleges a student can pick, from the Department of Basic Education's
  EMIS list (2025) plus the 50 public TVET colleges. To refresh it, download National.xlsx, run
  `python scripts/build_school_list.py National.xlsx`, commit the new file and run `python manage.py load_schools`
  after the release. Only public facts about a school are kept, never the names or numbers of staff.
- Once in each new calendar year a student in Grades 7–11 or NC(V) Levels 2–3 says whether they moved up. The old
  grade is saved in `StudentPastGrade`, and courses paid for in it stay open. Staff correct mistakes in the admin.
- Limits for visitors count by the address that the gateway adds last. Reads by the website's own server, over
  loopback without a forwarded address, are not limited, because they stand for every visitor.
