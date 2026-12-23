"""Staging-only connection boundary for private Amaris Assistant records."""

from pathlib import Path

import dj_database_url

STAGING_PROJECT = "atyhhjwwxgzeurnwayay"
SCHEMA = "amaris_assistant"
RUNTIME_ALIAS = "assistant"
MIGRATION_ALIAS = "assistant_schema"
RUNTIME_ROLE = "amaris_assistant_app"
MIGRATION_ROLE = "postgres"
SUPABASE_CA = Path(__file__).with_name("supabase-prod-ca-2021.crt")


def build_connection(url: str, *, migration=False) -> dj_database_url.DBConfig:
    """Accept only the verified staging Supabase project's direct or session endpoint."""
    try:
        config = dj_database_url.parse(url, conn_max_age=0, conn_health_checks=True)
        user = config["USER"]
        host = config["HOST"].lower().rstrip(".")
        port = str(config.get("PORT") or "5432")
        role = MIGRATION_ROLE if migration else RUNTIME_ROLE
        direct = host == f"db.{STAGING_PROJECT}.supabase.co" and user == role
        session = host.endswith(".pooler.supabase.com") and user == f"{role}.{STAGING_PROJECT}"
        if (
            config["ENGINE"] != "django.db.backends.postgresql"
            or config["NAME"] != "postgres"
            or not config["PASSWORD"]
            or port != "5432"
            or not (direct or session)
        ):
            raise ValueError()
    except (KeyError, AttributeError, TypeError, ValueError):
        raise ValueError("Assistant PostgreSQL must use the verified staging project and dedicated role.") from None

    # Never inherit query options that can change SSL or fall through to public.
    config["HOST"] = host
    config["PORT"] = "5432"
    config["OPTIONS"] = {
        "sslmode": "verify-full",
        "sslrootcert": str(SUPABASE_CA),
        "connect_timeout": 5,
        "options": f"-c search_path={SCHEMA} -c statement_timeout=12000 -c lock_timeout=5000",
    }
    config["DISABLE_SERVER_SIDE_CURSORS"] = True
    return config


class AssistantDatabaseRouter:
    def db_for_read(self, model, **hints):
        if model._meta.app_label == "assistant_history":
            return RUNTIME_ALIAS
        return None

    db_for_write = db_for_read

    def allow_relation(self, obj1, obj2, **hints):
        left = obj1._meta.app_label == "assistant_history"
        right = obj2._meta.app_label == "assistant_history"
        return left and right if left or right else None

    def allow_migrate(self, db, app_label, **hints):
        if db in {RUNTIME_ALIAS, MIGRATION_ALIAS} or app_label == "assistant_history":
            return db == MIGRATION_ALIAS and app_label == "assistant_history"
        return None
