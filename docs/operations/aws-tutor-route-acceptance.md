# AWS staging tutor route acceptance

Baseline: `32c416cf256bf8ca69b680de7ccefdd58d2a24c5`, observed at the live AWS staging version endpoint in run 46884182488. No application source backport from the historical October branch is needed for the registered tutor/applicant endpoints. This PR adds a route/authorization contract and retains the existing ownership, applicant, finance, library and personnel regressions.

- Run the isolated PostgreSQL/Valkey contract workflow; it does not publish images, contact live providers or deploy.
- The protected AWS browser acceptance in run 46878584779 passed real tutor sign-in, six viewport widths and session persistence on the earlier deployed gateway correction. Repeat against the exact current application release after singleton services are healthy.
- Run 46882446466 verifies private dual-store personnel PDFs and one accepted SMTP sample; confirm actual inbox and live UI before claiming complete personnel deployment.
- Run 46880439125 proves signed synthetic attendance matching and replay protection, not a genuine Zoom participant event.
- Recruitment administrator email is a separate requirement (#390/#391). The current acknowledgement service addresses only the applicant; do not close these issues on route tests.
- For #412, require fresh independent production backup, genuine PayFast sandbox settlement, private invoice and all three receipts, security/review gates and distinct production ECS/SSM/DB identity. Production remains on hold.
- Release only through the approved AWS ECS pipeline with immutable ECR digests, blue-green deployment, automatic rollback and healthy Worker/Beat. Keep private AWS S3 and Supabase stores and the two existing hosts. No automatic deployment is added by this PR.
- A verified commit signature and independent review are required where branch rules demand them. Do not relax protection.
