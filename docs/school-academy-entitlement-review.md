# School coverage and Academy service authorization: PR #609 source review

## What is implemented

- School uploads create `LearnerEnrollment` records after validated confirmation. One-time
  setup creates a non-staff, non-superuser Django account intentionally marked inactive; the
  dedicated `SchoolLearnerBackend` allows only an eligible school learner to start or resume
  that session. The standard Django account and staff entry points do not accept it.
- `school_portal.billing.issue_invoice()` snapshots the cohort in `SchoolInvoiceSeat`.
  `current_paid_seat()` requires the seat's invoice to belong to the same institution, a
  recorded settlement, paid time not in the future, and unexpired coverage. Payment for an
  earlier invoice does not grant a later upload coverage. An extension or supplemental invoice
  needs its own product/billing rule.
- Verified school learners can reach the Django learner homepage. No school invoice or sponsor
  payment creates a retail `StudentRecord`, `Enrollment`, `Payment` or `LiveClassBooking`.

## Exact disconnect

| Entry point | Current identity and policy |
| --- | --- |
| `/schools/learners/login/`, `/schools/learners/` | Django cookie from `school_portal.learner_auth.SchoolLearnerBackend`, with school verification, setup, applicable consent/terms, and current payment checked again on session load. |
| `frontend/lib/student-api.ts` and `frontend/app/api/auth-state/route.ts` | Next.js protected calls require a verified Supabase session, fetch its bearer token, and send it to Django. Existing frontend auth state tells users about the Supabase identity, not the school session. |
| `/api/v1/student/courses/`, `/api/v1/student/lessons/<course>/<lesson>/`, `/api/v1/student/progress/`, `/api/v1/student/resume/<course>/` | `content.student_views.StudentAPIView` accepts `SupabaseStudentAuthentication` only; existing content is scoped to `request.user.student` and active or completed retail `Enrollment`. Lesson publication rules also apply. |
| `/api/v1/student/checkout/`, `/api/v1/student/payments/<reference>/` | Same bearer identity; product and payment must belong to the `StudentRecord`. |
| `/api/v1/student/live-classes/checkout/`, `/api/v1/student/live-classes/bookings/<reference>/` | `content.live_class_views.LiveClassStudentAPIView` also requires Supabase; checkout uses a separate paid booking, and status exposes the Zoom link only for a confirmed owned booking. |
| Supabase student auth | `content.authentication.SupabaseStudentAuthentication` validates the bearer with Supabase Auth and verified email, then links by verified Supabase subject to `StudentRecord`. A school Django session contributes no bearer token or Supabase subject. |

Do not treat successful school sign-in as website-wide service access. Do not blindly add the
Django backend to all protected DRF classes; it would turn retail checkout, payment status,
acceptance helpers and booking into unintended authorization targets.

## Smallest safe next increment

1. Agree what is **included** in a school seat: which published courses/library resources/AI
   usage and quotas, and whether any tutoring hours are included. Define separate charges and
   allowances for live bookings, subscriptions, commercial courses, commissions, video requests
   and any other product. A request to unblock navigation is not approval to grant all products.
2. Add a school-owned entitlement resolver keyed by the verified school learner account and
   paid `SchoolInvoiceSeat`, with a server-maintained allowlist or versioned plan grants scoped
   to exact resources (including institution/programme restrictions where applicable). Make
   expiry/revocation effective on each protected request; do not copy a perpetual retail
   `Enrollment` from a time-limited school invoice. Gate the initial release off by default.
3. Start with **one read-only included course or lesson** on a school-specific Django endpoint.
   Revalidate the actual session's backend and `SchoolLearnerBackend` eligibility; use private
   no-store responses. Keep the Academy APIs unchanged in this slice. Record separate school
   progress keyed to the school learner if needed; cookie-backed mutation endpoints must
   enforce CSRF and exact ownership before any write.
4. If the existing frontend must combine profiles, implement explicit one-time, short-lived
   account binding with proof of the existing verified Supabase session and the exact
   existing authenticated school learner session. Bind opaque immutable IDs transactionally
   with uniqueness and audit, not by equality of emails or unsigned request claims. Current
   upload duplicate checks already reject direct emails present in the Academy student
   table, so any supported existing-account migration must also define a reviewed collision
   flow. Never make a guardian email a lookup key for a child account; siblings without
   direct email can stay in the school-native realm. Do not provision inferred Supabase
   accounts for them.
5. Staging acceptance (synthetic only): settled covered seat passes exact included resource;
   unpaid, expired, future-dated, unpaid late upload, other-school/learner IDs, unverified
   claims, unrelated Supabase account, unpublished lesson, and non-included premium
   resource fail. Separately confirm sponsor view remains redacted, zero retail products are
   created by school settlement, an included user's owned progress only, and protected media
   access expires appropriately. Paid eligibility is not proof of actual playback or email.

## Official directory status in this candidate

- The repeatable importer defaults to dry run; `--apply` is explicit, checksum pinned,
  and absent rows are marked missing rather than deleted. DBE Q3 2025 pin expects
  25,527 EMIS schools and projects no staff contact data. This is a source/implementation
  check, not evidence of a live import.
- The current public DHET parent roster reconciles 50 colleges with provider IDs. Those
  parent rows are not self-claimable campuses. The archived 2023 provider coding register
  contains 289 child codes, but is not proof of current campuses; no unaudited campus data
  is promoted. `DHET-CAMPUS` needs a reviewed current structured official export, hash,
  publication URL/date, and IDs joined to the provider register and current parents.
- CET Gazette 53766/notice 6895 identifies nine public colleges but does not supply
  college-level EMIS IDs/towns. These are searchable references with manual review, not
  invented or automatically claimable identifiers.
- An IEB overlay requires a supplied official audited NatEmis list and verified publication
  URL/hash; no such export was supplied. Independent schools from DBE can be searched but
  do not get inferred IEB status.

The attached isolated negative integration test demonstrates that a genuinely eligible,
synthetically paid school session does not authenticate the existing Academy GET/checkout
endpoints or provision retail objects. It is not an entitlement activation implementation.
