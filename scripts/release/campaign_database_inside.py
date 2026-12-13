"""Run inside the exact healthy staging backend. Outputs only status or wrapped credentials."""
import base64
import os
import re
import secrets
import sys
import traceback
import tempfile
from pathlib import Path
from urllib.parse import quote

ROLE = "amaris_campaign_staging"
PROJECT = "atyhhjwwxgzeurnwayay"
MARKER = "Amaris staging campaign credential v1"
PERMS = {
    "marketing_campaignbrief": "SELECT",
    "marketing_stagedcampaign": "SELECT, INSERT",
    "content_announcement": "SELECT, INSERT",
    "content_announcementmedia": "SELECT, INSERT",
}


def run():
    # Import only the rendered Django database configuration from the running staging processes.
    config = None
    for entry in sorted(Path("/proc").iterdir(), key=lambda p: not p.name.isdigit()):
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            values = dict(part.split(b"=", 1) for part in (entry / "environ").read_bytes().split(b"\0") if b"=" in part)
            ds = values.get(b"DATABASE_URL", b"").decode()
        except (OSError, UnicodeError):
            continue
        if ds and PROJECT in ds:
            config = ds
            break
    if not config:
        raise RuntimeError("NoVerifiedStagingDatabaseEnvironment")
    os.environ["DATABASE_URL"] = config
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
    os.environ.setdefault("DJANGO_SECRET_KEY", secrets.token_urlsafe(64))
    os.environ["DATABASE_SSL_REQUIRED"] = "true"
    import django

    django.setup()
    from django.conf import settings
    from django.db import connection, transaction
    from django.db.migrations.executor import MigrationExecutor

    db = settings.DATABASES["default"]
    host, user = db["HOST"], db["USER"]
    pooled = host.endswith(".pooler.supabase.com") and user.endswith("." + PROJECT)
    assert db["ENGINE"] == "django.db.backends.postgresql"
    assert host == f"db.{PROJECT}.supabase.co" or pooled
    assert db["NAME"] == "postgres"
    assert db["OPTIONS"].get("sslmode") in {"require", "verify-ca", "verify-full"}

    action, pub = sys.argv[1:3]
    from psycopg import sql
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '2500ms'")
        cur.execute("SELECT pg_advisory_xact_lock(2811719002)")
        cur.execute("SELECT current_setting('server_version_num')::int, rolcreaterole OR rolsuper "
                    "FROM pg_roles WHERE rolname=current_user")
        version, allowed = cur.fetchone()
        if not allowed:
            raise RuntimeError("StagingDatabaseLoginCannotCreateRoles")
        cur.execute("SELECT shobj_description(oid, 'pg_authid'), rolcanlogin FROM pg_roles WHERE rolname=%s", [ROLE])
        prior = cur.fetchone()
        if prior and prior[0] != MARKER:
            raise RuntimeError("ExistingRoleOwnershipNotVerified")
        identifier = sql.Identifier(ROLE)
        if action == "enable":
            assert prior is not None
            # The ledger is internal, even where the provider pre-grants public-schema API tables.
            cur.execute("ALTER TABLE public.marketing_stagedcampaign ENABLE ROW LEVEL SECURITY")
            cur.execute("REVOKE ALL ON TABLE public.marketing_stagedcampaign FROM PUBLIC")
            for api_role in ("anon", "authenticated"):
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", [api_role])
                if cur.fetchone():
                    cur.execute(sql.SQL("REVOKE ALL ON TABLE public.marketing_stagedcampaign FROM {}")
                                .format(sql.Identifier(api_role)))
            cur.execute("DROP POLICY IF EXISTS campaign_staging_select ON public.marketing_stagedcampaign")
            cur.execute("DROP POLICY IF EXISTS campaign_staging_insert ON public.marketing_stagedcampaign")
            cur.execute(sql.SQL("CREATE POLICY campaign_staging_select ON public.marketing_stagedcampaign "
                                "FOR SELECT TO {} USING (true)").format(identifier))
            cur.execute(sql.SQL("CREATE POLICY campaign_staging_insert ON public.marketing_stagedcampaign "
                                "FOR INSERT TO {} WITH CHECK (true)").format(identifier))
            if not prior[1]:
                cur.execute(sql.SQL("ALTER ROLE {} LOGIN").format(identifier))
            print("CAMPAIGN_STAGING_LOGIN_ENABLED", flush=True)
            return
        if action == "disable":
            if prior is not None:
                cur.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(identifier))
            print("CAMPAIGN_STAGING_LOGIN_DISABLED", flush=True)
            return
        assert action == "prepare" and (prior is None or not prior[1])

        target = ("marketing", "0003_stagedcampaign")
        with tempfile.TemporaryDirectory(prefix="campaign-migration-") as tmp:
            folder = Path(tmp) / "campaign_scoped_migrations"
            folder.mkdir()
            (folder / "__init__.py").touch()
            from importlib import import_module
            for name in ("0001_initial", "0002_private_campaign_permissions"):
                existing = Path(import_module(f"marketing.migrations.{name}").__file__)
                (folder / existing.name).write_bytes(existing.read_bytes())
            (folder / "0003_stagedcampaign.py").write_bytes(base64.b64decode(sys.argv[3], validate=True))
            sys.path.insert(0, tmp)
            settings.MIGRATION_MODULES = {**settings.MIGRATION_MODULES, "marketing": folder.name}
            executor = MigrationExecutor(connection)
            plan = executor.migration_plan([target])
            if plan and [(migration.app_label, migration.name, backwards) for migration, backwards in plan] != [
                ("marketing", "0003_stagedcampaign", False)
            ]:
                raise RuntimeError("UnexpectedMigrationPlan")
            if plan:
                executor.migrate([target], plan=plan)
        password = secrets.token_urlsafe(38)
        connection.ensure_connection()
        verifier = connection.connection.pgconn.encrypt_password(password.encode(), ROLE.encode(), b"scram-sha-256").decode()
        cur.execute(sql.SQL(("ALTER" if prior else "CREATE") + " ROLE {} NOLOGIN NOINHERIT NOCREATEDB "
                            "NOCREATEROLE NOSUPERUSER NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 3 PASSWORD {}")
                    .format(identifier, sql.Literal(verifier)))
        cur.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(identifier, sql.Literal(MARKER)))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE postgres TO {}").format(identifier))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(identifier))
        for table, privileges in PERMS.items():
            cur.execute(sql.SQL("GRANT " + privileges + " ON TABLE {} TO {}")
                        .format(sql.Identifier("public", table), identifier))
            cur.execute("SELECT relrowsecurity FROM pg_class WHERE oid=%s::regclass", [f"public.{table}"])
            if cur.fetchone()[0]:
                # A dedicated Postgres login, never a new API user or table-wide RLS exception.
                for op in (["SELECT"] if table == "marketing_campaignbrief" else ["SELECT", "INSERT"]):
                    name = sql.Identifier(f"campaign_staging_{op.lower()}")
                    qualified = sql.Identifier("public", table)
                    cur.execute(sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(name, qualified))
                    predicate = "WITH CHECK (true)" if op == "INSERT" else "USING (true)"
                    cur.execute(sql.SQL("CREATE POLICY {} ON {} FOR " + op + " TO {} " + predicate)
                                .format(name, qualified, identifier))
            if table != "marketing_campaignbrief":
                cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", [f"public.{table}"])
                seq = cur.fetchone()[0]
                assert seq and re.fullmatch(r"public\.[a-z0-9_]+", seq)
                cur.execute(sql.SQL("GRANT USAGE ON SEQUENCE {} TO {}")
                            .format(sql.Identifier(*seq.split(".")), identifier))

        # No inherited memberships, table writes elsewhere, or DDL access.
        cur.execute("SELECT count(*) FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s)", [ROLE])
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT has_schema_privilege(%s,'public','CREATE')", [ROLE])
        assert not cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname IN ('public','auth','storage') AND c.relkind IN ('r','p','v','m','f') "
                    "AND NOT (n.nspname='public' AND c.relname=ANY(%s)) "
                    "AND has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')",
                    [list(PERMS), ROLE])
        assert cur.fetchone()[0] == 0
        target_user = f"{ROLE}.{PROJECT}" if pooled else ROLE
        assert re.fullmatch(r"[a-z0-9.-]+", host)
        dsn = f"postgresql://{target_user}:{quote(password, safe='')}@{host}:{int(db['PORT'] or 5432)}/postgres?sslmode=require"
        key = serialization.load_pem_public_key(base64.b64decode(pub, validate=True))
        assert key.key_size == 4096
        wrapped = key.encrypt(dsn.encode(), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                                        algorithm=hashes.SHA256(), label=None))
    print("CAMPAIGN_DB_WRAPPED " + base64.b64encode(wrapped).decode(), flush=True)


if __name__ == "__main__":
    try:
        run()
    except BaseException as error:
        # Do not put DSNs, secret material, SQL arguments, or provider exception text in SSM logs.
        detail = str(error) if isinstance(error, RuntimeError) and re.fullmatch(r"[A-Za-z]+", str(error)) else ""
        line = next((str(f.lineno) for f in reversed(traceback.extract_tb(error.__traceback__)) if f.filename == "<stdin>"), "")
        print(f"CAMPAIGN_DB_BLOCKED {type(error).__name__} {getattr(error,'sqlstate','') or ''} {line} {detail}", flush=True)
        raise SystemExit(1) from None
