# Assistant-only staging PostgreSQL

This candidate does not change the site's default database, the existing booking and payments schema, or ECS service configuration. It replaces the original, never-run `content.0033_private_assistant_history` draft with a separate Django app and database alias. Do not use the earlier staging release script or run the old migration. The same frontend from PR #554 works with the new backend.

## Trust and scope

- The verified target is the existing Supabase **amaris-mathematics-academy-staging** project (`atyhhjwwxgzeurnwayay`). It is separate from the production project. The connection parser rejects production, non-PostgreSQL engines, non-staging hosts and usernames, and the transaction pooler. Use the project's direct connection or its session pooler on port 5432. This candidate is staging-only.
- `assistant` is a dedicated runtime alias with search path restricted to `amaris_assistant`. Assistant profile and chat models cannot route to the default database. A missing, invalid, or unreachable connection disables only Assistant storage. No registration, payments, course data or verification tokens are copied.
- Use TLS with certificate verification; on staging verify the runner and tasks trust the actual Supabase endpoint certificate. Do not fall back to unverified TLS. If a project CA is required, install the verified provider CA in the image/system trust store first.
- The runtime account has schema usage and read/write to the two history tables (plus required sequence usage), but cannot change schema, read the migration ledger, or delete rows. It does not inherit any Supabase Data API role. RLS and revoked Data API grants apply even if defaults grant access. The API still checks ownership using verified account UUIDs.
- The admin connection is for the explicitly invoked migration command only. It is never injected into the web, worker or scheduler. The command checks the staging endpoint and schema owner, uses a migration lock, and refuses to migrate any other app or the default database.

## Next release, after authorization

1. The staging project owner creates the dedicated login `amaris_assistant_app` with `NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`, with no role memberships. Set a generated password through an approved secret-management surface. Do not put passwords or connection URLs in GitHub repository Variables, chat, shell history or workflow logs.
2. Store the runtime-only DSN in staging AWS Systems Manager as SecureString at `/amaris/aws-staging/assistant/database-url`. This is a proposed name, not a provisioned secret. Grant the existing staging **web execution role** access only to that secret and the required KMS key, then map it to `AMARIS_ASSISTANT_DATABASE_URL` in the backend container. Do not replace the task's existing `DATABASE_URL`. Workers need neither credential.
3. In the protected migration job, supply the verified staging administrator DSN as temporary `AMARIS_ASSISTANT_MIGRATION_DATABASE_URL`. Run `python manage.py prepare_assistant_postgres` in the exact approved backend candidate. Do not run a generic migration against the Assistant runtime role. The command is repeatable and will only create or update the dedicated schema and its permissions.
4. Before routing real traffic, verify from the same AWS network that both tasks trust the endpoint, the dedicated PostgreSQL role can write and resume only an owned synthetic chat, anonymous/other-account access is rejected, bookings and payments still use their original database, and rollback remains armed. The previous paused rollout was rolled back; a new worker pause requires fresh authorization.
5. Roll back by restoring the previous application images. Keep the dedicated schema and any saved conversations. Do not reverse the migration or delete histories as part of rollback. Any retention or deletion work should be authorized separately.

No live schema, database role, secret, ECS deployment, or AWS capacity was created while preparing this draft.
