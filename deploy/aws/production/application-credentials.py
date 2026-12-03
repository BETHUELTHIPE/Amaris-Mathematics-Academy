"""Bootstrap the production-only Django key and restricted database login."""

import base64
from hashlib import pbkdf2_hmac, sha256
import hmac
import json
import os
from pathlib import Path
import secrets
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

import boto3
from botocore.exceptions import ClientError
import psycopg

PROJECT = "epkcuseloinygkakxxdu"
ROLE = "amaris_production_app"
ROOT = "/amaris/production"
DATABASE = ROOT + "/database-url"
PENDING = ROOT + "/bootstrap/database-url"
DJANGO_KEY = ROOT + "/application/django-secret-key"
CA_FILE = "certificates/supabase-production-ca.crt"
TLS_OPTIONS = f"sslmode=verify-full&sslrootcert=/app/{CA_FILE}"
APP_TABLE = r"^(auth_|content_|django_|student_)"
TABLE_SELECT = f"""
    SELECT c.oid, n.nspname, c.relname, c.relrowsecurity
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND c.relname ~ '{APP_TABLE}'
"""


def verifier(password):
    salt = secrets.token_bytes(16)
    salted = pbkdf2_hmac("sha256", password.encode(), salt, 4096)
    client_key = hmac.digest(salted, b"Client Key", "sha256")
    server_key = hmac.digest(salted, b"Server Key", "sha256")
    def encode(value):
        return base64.b64encode(value).decode("ascii")

    return f"SCRAM-SHA-256$4096:{encode(salt)}${encode(sha256(client_key).digest())}:{encode(server_key)}"


def role_sql(password):
    return f"""
    DO $amaris$
    DECLARE
        app_table record;
        app_sequence record;
        scope_count integer;
    BEGIN
        PERFORM pg_advisory_xact_lock(hashtext('{ROLE}'));
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
            RETURN;
        END IF;
        SELECT count(*) INTO scope_count FROM ({TABLE_SELECT}) scoped;
        IF scope_count = 0 OR to_regclass('public.django_migrations') IS NULL
            OR to_regclass('public.content_tutorapplication') IS NULL THEN
            RAISE EXCEPTION 'Could not verify the Django schema';
        END IF;
        CREATE ROLE {ROLE} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOREPLICATION NOBYPASSRLS PASSWORD '{verifier(password)}';
        EXECUTE format('GRANT CONNECT ON DATABASE %I TO {ROLE}', current_database());
        GRANT USAGE ON SCHEMA public TO {ROLE};

        FOR app_table IN {TABLE_SELECT} LOOP
            IF app_table.relname = 'django_migrations' THEN
                EXECUTE format('GRANT SELECT ON %s TO {ROLE}', app_table.oid::regclass);
            ELSE
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %s TO {ROLE}', app_table.oid::regclass);
            END IF;
            IF app_table.relrowsecurity THEN
                EXECUTE format(
                    'CREATE POLICY amaris_production_app_access ON %s FOR %s TO {ROLE} USING (true)%s',
                    app_table.oid::regclass,
                    CASE WHEN app_table.relname = 'django_migrations' THEN 'SELECT' ELSE 'ALL' END,
                    CASE WHEN app_table.relname = 'django_migrations' THEN '' ELSE ' WITH CHECK (true)' END
                );
            END IF;
        END LOOP;

        FOR app_sequence IN
            SELECT DISTINCT s.oid
            FROM pg_class s
            JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = s.oid
            JOIN ({TABLE_SELECT}) t ON t.oid = d.refobjid
            WHERE s.relkind = 'S' AND d.refclassid = 'pg_class'::regclass
              AND d.deptype IN ('a', 'i') AND t.relname <> 'django_migrations'
        LOOP
            EXECUTE format('GRANT USAGE ON SEQUENCE %s TO {ROLE}', app_sequence.oid::regclass);
        END LOOP;
    END
    $amaris$
    """


def verify_connection(db):
    db.execute("SET TRANSACTION READ ONLY")
    role, restricted = db.execute("""
        SELECT current_user, NOT (rolsuper OR rolinherit OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
        FROM pg_roles WHERE rolname = current_user
    """).fetchone()
    assert role == ROLE and restricted
    rows = db.execute(f"""
        SELECT relname, has_table_privilege(oid, 'SELECT'),
            has_table_privilege(oid, 'INSERT'), has_table_privilege(oid, 'UPDATE'),
            has_table_privilege(oid, 'DELETE'),
            NOT relrowsecurity OR EXISTS (
                SELECT FROM pg_policies p
                WHERE p.schemaname = nspname AND p.tablename = relname
                  AND p.policyname = 'amaris_production_app_access'
                  AND p.roles = ARRAY[current_user::name]
            )
        FROM ({TABLE_SELECT}) scoped
    """).fetchall()
    assert len(rows) > 1
    for name, read, insert, update, delete, rls in rows:
        expected_write = name != "django_migrations"
        assert read and rls and insert == update == delete == expected_write
    assert not db.execute("SELECT has_schema_privilege(current_user, 'public', 'CREATE')").fetchone()[0]
    db.execute("SELECT 1 FROM public.content_tutorapplication LIMIT 0")
    db.execute("SELECT 1 FROM public.django_migrations LIMIT 0")
    return len(rows)


def read_param(ssm, name):
    try:
        entry = ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]
    except ssm.exceptions.ParameterNotFound:
        return None
    assert entry["Type"] == "SecureString"
    return entry["Value"]


def initialize_param(ssm, name, value):
    try:
        ssm.put_parameter(
            Name=name, Value=value, Type="SecureString", Tier="Standard", Overwrite=False,
            Tags=[{"Key": "Project", "Value": "Amaris"}, {"Key": "Environment", "Value": "production"}],
        )
    except ssm.exceptions.ParameterAlreadyExists:
        pass
    return read_param(ssm, name)


def supabase(path, payload=None):
    token = os.environ.get("PRODUCTION_MANAGEMENT_TOKEN")
    if not token:
        raise RuntimeError("Production Supabase management credential missing")
    request = Request(
        f"https://api.supabase.com/v1/projects/{PROJECT}/{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=25) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Production Supabase Management API returned HTTP {exc.code} for {path}") from None


def pooler_host():
    try:
        rows = supabase("config/database/pooler")
    except RuntimeError:
        rows = []
    locations = [
        row.get("connection_string") or row.get("connectionString")
        for row in rows if row.get("database_type") == "PRIMARY"
    ]
    locations.append(os.environ.get("PRODUCTION_DB_ENDPOINT_SOURCE"))
    for item in filter(None, locations):
        # The management API can return bracketed password placeholders, which
        # are not legal URL authority characters. Pooler discovery needs no password.
        scheme, protocol, remainder = item.partition("://")
        userinfo, separator, endpoint = remainder.rpartition("@")
        if scheme not in ("postgres", "postgresql") or not protocol or not separator:
            continue
        username = userinfo.split(":", 1)[0]
        parsed = urlsplit(f"{scheme}://{username}@{endpoint}")
        if (parsed.hostname and parsed.hostname.endswith(".pooler.supabase.com")
                and (parsed.username or "").endswith("." + PROJECT) and parsed.path == "/postgres"):
            return parsed.hostname
    raise RuntimeError("No verified project-specific Supabase pooler endpoint is available")


def verify_dsn(dsn):
    parsed = urlsplit(dsn)
    assert parsed.scheme == "postgresql" and parsed.username == ROLE + "." + PROJECT
    assert (parsed.hostname or "").endswith(".pooler.supabase.com") and parsed.port == 5432
    assert parsed.password and parsed.path == "/postgres" and parsed.query == TLS_OPTIONS
    ca_path = Path(__file__).resolve().parents[3] / "backend" / CA_FILE
    try:
        with psycopg.connect(dsn, sslrootcert=str(ca_path), connect_timeout=15) as db:
            return verify_connection(db)
    except psycopg.OperationalError as exc:
        message = str(exc).lower()
        failures = {
            "certificate verify failed": "certificate did not validate",
            "does not match host name": "server certificate hostname mismatch",
            "tenant or user not found": "pooler could not resolve the project login",
            "password authentication failed": "pooler rejected the password",
            "timeout expired": "connection timed out",
            "connection refused": "pooler connection refused",
        }
        detail = next((label for part, label in failures.items() if part in message), "unclassified connection failure")
        raise RuntimeError(f"Supabase session pooler: {detail}") from None


def main():
    aws = boto3.Session(region_name="eu-north-1")
    assert aws.client("sts").get_caller_identity()["Account"] == "110156539003"
    ssm = aws.client("ssm")
    key = read_param(ssm, DJANGO_KEY) or initialize_param(ssm, DJANGO_KEY, secrets.token_urlsafe(64))
    assert key and len(key) >= 50
    print("PASS: dedicated production Django signing key is encrypted in Parameter Store.", flush=True)

    final = read_param(ssm, DATABASE)
    pending = read_param(ssm, PENDING)
    if pending:
        pending = urlunsplit(urlsplit(pending)._replace(query=TLS_OPTIONS))
    if not final:
        if not pending:
            host = pooler_host()
            candidate = urlunsplit((
                "postgresql", f"{ROLE}.{PROJECT}:{secrets.token_urlsafe(48)}@{host}:5432",
                "/postgres", TLS_OPTIONS, "",
            ))
            pending = initialize_param(ssm, PENDING, candidate)
        pending_url = urlsplit(pending)
        assert pending_url.username == ROLE + "." + PROJECT and pending_url.password
        supabase("database/query", {"query": role_sql(pending_url.password), "read_only": False})
        verify_dsn(pending)
        final = initialize_param(ssm, DATABASE, pending)
        assert hmac.compare_digest(final, pending)

    tables = verify_dsn(final)
    if pending and hmac.compare_digest(final, pending):
        ssm.delete_parameter(Name=PENDING)
    print(f"PASS: dedicated production runtime login verified over TLS for {tables} Django tables.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, AssertionError, ClientError, psycopg.Error, OSError, ValueError, TypeError) as exc:
        # Never print psycopg details, raw API responses, role verifiers or DSNs.
        detail = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        print(f"BLOCK: production application credential bootstrap: {detail}.", file=sys.stderr)
        sys.exit(1)
