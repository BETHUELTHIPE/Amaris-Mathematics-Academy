-- Provision through an authorized Supabase database administrator.
-- Dedicated login with SELECT only on this view must be created separately.
-- Never expose this view to anon/authenticated/public roles.
CREATE SCHEMA IF NOT EXISTS amaris_reporting;
REVOKE ALL ON SCHEMA amaris_reporting FROM PUBLIC;
CREATE OR REPLACE VIEW amaris_reporting.student_registrations WITH (security_barrier=true) AS
SELECT id AS account_id, created_at AS registered_at, email_confirmed_at AS verified_at,
       raw_user_meta_data->>'first_name' AS first_name,
       raw_user_meta_data->>'last_name' AS last_name,
       email, raw_user_meta_data->>'mobile' AS mobile,
       raw_user_meta_data->>'institution' AS institution,
       raw_user_meta_data->>'academic_level' AS academic_level,
       raw_user_meta_data->>'province' AS province
FROM auth.users
WHERE NULLIF(raw_user_meta_data->>'academic_level','') IS NOT NULL
  AND NULLIF(raw_user_meta_data->>'terms_accepted_at','') IS NOT NULL
  AND email IS NOT NULL
  AND deleted_at IS NULL;
REVOKE ALL ON amaris_reporting.student_registrations FROM PUBLIC;
-- Review source coverage, legacy accounts, staff identities and student profiles before enabling.
-- GRANT USAGE ON SCHEMA amaris_reporting TO <dedicated_readonly_role>;
-- GRANT SELECT ON amaris_reporting.student_registrations TO <dedicated_readonly_role>;
