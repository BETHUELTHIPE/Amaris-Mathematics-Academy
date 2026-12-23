from collections.abc import Mapping
from typing import Any


def assert_supabase_database(database: Mapping[str, Any], project_ref: str) -> None:
    """Fail closed when a protected environment is not using the configured Supabase Postgres project."""
    ref = project_ref.strip().lower()
    if not ref:
        raise RuntimeError(
            "Set SUPABASE_PROJECT_REF (Supabase) or AWS_RDS_DATABASE_HOST (Amazon RDS) to name the database."
        )

    engine = str(database.get("ENGINE", "")).strip()
    host = str(database.get("HOST", "")).strip().lower().rstrip(".")
    user = str(database.get("USER", "")).strip().lower()

    if engine != "django.db.backends.postgresql":
        raise RuntimeError("Protected staging/production environments must use Supabase PostgreSQL.")

    direct_host = f"db.{ref}.supabase.co"
    expected_pooler_user = f"postgres.{ref}"

    direct_connection = host == direct_host and user == "postgres"
    pooled_connection = host.endswith(".pooler.supabase.com") and user == expected_pooler_user

    if not (direct_connection or pooled_connection):
        raise RuntimeError("Protected staging/production DATABASE_URL must point to the configured Supabase project.")


def assert_rds_database(database: Mapping[str, Any], expected_host: str) -> None:
    """Fail closed when a protected environment is not using its named Amazon RDS endpoint over TLS."""
    expected = expected_host.strip().lower().rstrip(".")
    if not expected.endswith(".rds.amazonaws.com"):
        raise RuntimeError("AWS_RDS_DATABASE_HOST must be the full Amazon RDS endpoint, without a port or URL.")

    if str(database.get("ENGINE", "")).strip() != "django.db.backends.postgresql":
        raise RuntimeError("Protected staging/production environments must use PostgreSQL.")
    if str(database.get("HOST", "")).strip().lower().rstrip(".") != expected:
        raise RuntimeError("Protected staging/production DATABASE_URL must point to the configured RDS endpoint.")
    if (database.get("OPTIONS") or {}).get("sslmode") not in {"require", "verify-ca", "verify-full"}:
        raise RuntimeError("RDS connections must use TLS. Set DATABASE_SSL_REQUIRED=true.")


def assert_protected_database(database: Mapping[str, Any], *, supabase_ref: str, rds_host: str) -> None:
    """Check the one provider configured for this environment. Naming both is ambiguous, so it is refused."""
    if rds_host.strip():
        if supabase_ref.strip():
            raise RuntimeError("Set either AWS_RDS_DATABASE_HOST or SUPABASE_PROJECT_REF, not both.")
        assert_rds_database(database, rds_host)
        return
    assert_supabase_database(database, supabase_ref)
