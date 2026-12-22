# Tutor Library: teaching grades and levels

A verified, active member of the Django Tutors group sees only the exact
curriculum and level pairs assigned to them. A tutor may have multiple pairs.
Grade 10 CAPS does not grant Grade 10 IEB. Tutors' own uploads do not bypass
the restriction, and both preview and download check access before storage is
opened or an S3 URL is signed.

## Set up or revoke access

1. In Django Admin, a superuser opens **Tutor teaching scopes**.
2. Add the approved tutor, curriculum and canonical level (for example,
   CAPS / Grade 10, IEB / Grade 11, or NC(V) / NCV Level 3).
3. Add a separate row for each additional pair, or deactivate an existing
   row to remove it. Never use recruitment claims or tutor-entered
   availability to grant access automatically. Only add scopes confirmed by
   Amaris. An empty scope gives an empty Library and blocks uploads.
4. Check the dashboard as that tutor. An existing signed download may
   remain usable until its short expiry; subsequent requests cannot sign
   another link for a revoked grade.

The licensed Siyavula archive contains CAPS books only. IEB and NC(V) tutors
see published, sharing-permitted and correctly tagged Library resources
for their assigned scope; this change does not invent or mirror content.

## Staging acceptance

Rehearse with synthetic verified tutors: one tutor with two approved pairs,
another with none, and a third with the same grade in a different curriculum.
Verify no access to a different grade, another curriculum, or an
unclassified item. Confirm that a same-grade denial does not open storage
or issue a signed URL. Verify admin revocation, and verify that student
Library access is unchanged. Before rollout, provision only Amaris-approved
teaching pairs on staging; otherwise existing tutors will correctly have
an empty grade-scoped Library. No backfill guesses an assignment.
