from collections.abc import Mapping
from typing import Any


def assert_supabase_database(database: Mapping[str, Any], project_ref: str) -> None:
    """Fail closed when a protected environment is not using the configured Supabase Postgres project."""
    ref = project_ref.strip().lower()
    if not ref:
        raise RuntimeError("SUPABASE_PROJECT_REF must be configured when Supabase database enforcement is enabled.")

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


def enforce_staging_rds(database: dict[str, Any], expected_host: str, ca_file: str) -> None:
    """Pin Django's primary staging database to the approved private RDS instance."""
    import re
    from pathlib import Path

    host = expected_host.strip().lower()
    if (
        not re.fullmatch(r"amaris-staging-postgres-secondary\.[a-z0-9-]+\.eu-north-1\.rds\.amazonaws\.com", host)
        or database.get("ENGINE") != "django.db.backends.postgresql"
        or database.get("HOST") != host
        or str(database.get("PORT") or "5432") != "5432"
        or database.get("NAME") != "amaris_app_staging"
        or database.get("USER") not in {"amaris_app_staging", "amaris_app_staging_migrator"}
        or not database.get("PASSWORD")
    ):
        raise RuntimeError("AWS staging requires the approved RDS endpoint and a dedicated application database role.")

    bundle = Path(ca_file)
    if not bundle.is_absolute() or not bundle.is_file():
        raise RuntimeError("AWS staging RDS requires an absolute path to the AWS CA bundle.")

    # Strip DATABASE_URL query parameters, including hostaddr, service and sslmode.
    database["PORT"] = "5432"
    database["OPTIONS"] = {"sslmode": "verify-full", "sslrootcert": ca_file}
