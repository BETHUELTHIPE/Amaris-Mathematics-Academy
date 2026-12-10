"""One-time staging credential + schema activation. Does not update ECS."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import boto3
import psycopg
from botocore.exceptions import ClientError

from assistant_history.database import MIGRATION_ALIAS, RUNTIME_ROLE, SCHEMA, STAGING_PROJECT, build_connection

AWS_ACCOUNT = "110156539003"
REGION = "eu-north-1"
PARAMETER = "/amaris/aws-staging/assistant/database-url"
PREFIX = f"https://api.supabase.com/v1/projects/{STAGING_PROJECT}"
ROLE = RUNTIME_ROLE
GUARD = """
DO $guard$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'amaris_assistant_app')
     OR pg_catalog.to_regnamespace('amaris_assistant') IS NOT NULL THEN
    RAISE EXCEPTION 'assistant_schema_or_role_already_exists';
  END IF;
END
$guard$;
"""

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(token, suffix, body=None):
    if suffix not in ("/config/database/pooler", "/database/query", "/database/query/read-only"):
        raise RuntimeError("Unsupported management API destination")
    r = Request(PREFIX + suffix, method="POST" if body is not None else "GET",
                headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                data=json.dumps(body).encode() if body is not None else None)
    try:
        with build_opener(NoRedirect()).open(r, timeout=22) as response:
            raw = response.read(1_000_000)
        return json.loads(raw) if raw else None
    except HTTPError as error:
        print("Staging Supabase management endpoint returned HTTP", error.code, flush=True)
        raise RuntimeError("Supabase management request failed") from None
    except (URLError, ValueError, TimeoutError):
        raise RuntimeError("Supabase management request did not resolve; check live metadata before retrying") from None


def target_host(token):
    rows = request(token, "/config/database/pooler")
    if not isinstance(rows, list):
        raise RuntimeError("Unexpected staging pooler configuration")
    hosts = set()
    for row in rows:
        if row.get("database_type") != "PRIMARY":
            continue
        for candidate in (row.get("connectionString"), row.get("connection_string")):
            if isinstance(candidate, str):
                scheme, _, rest = candidate.partition("://")
                auth, separator, host_path = rest.rpartition("@")
                if not separator or scheme not in {"postgres", "postgresql"}:
                    continue
                parts = urlsplit(scheme + "://" + host_path)
                user = unquote(auth.split(":", 1)[0])
                if user.endswith("." + STAGING_PROJECT) and parts.hostname:
                    hosts.add(parts.hostname)
    if len(hosts) != 1:
        raise RuntimeError("Unable to identify a unique verified primary staging pooler")
    host, = hosts
    if not re.fullmatch(r"[a-z0-9.-]+\.pooler\.supabase\.com", host):
        raise RuntimeError("Unexpected staging pooler hostname shape")
    return host


def verifier(password):
    salt = secrets.token_bytes(18)
    rounds = 4096
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)
    client = hmac.digest(salted, b"Client Key", "sha256")
    server = hmac.digest(salted, b"Server Key", "sha256")
    enc = lambda value: base64.b64encode(value).decode("ascii")
    return f"SCRAM-SHA-256${rounds}:{enc(salt)}${enc(hashlib.sha256(client).digest())}:{enc(server)}"


def read_state(token):
    q = ("SELECT pg_catalog.to_regnamespace('amaris_assistant') IS NOT NULL AS schema_present, "
         "EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='amaris_assistant_app') AS role_present")
    rows = request(token, "/database/query/read-only", {"query": q})
    if not isinstance(rows, list) or len(rows) != 1:
        raise RuntimeError("Staging schema metadata could not be proven")
    return rows[0]


def get_or_store_runtime_param(ssm, host, absent):
    try:
        param = ssm.get_parameter(Name=PARAMETER, WithDecryption=True)["Parameter"]
        if param["Type"] != "SecureString":
            raise RuntimeError("Existing Assistant parameter is not SecureString")
        dsn = param["Value"]
    except ClientError as error:
        if error.response["Error"]["Code"] != "ParameterNotFound":
            raise RuntimeError("Unable to verify the Assistant staging secret") from None
        if not absent:
            raise RuntimeError("Assistant schema or role exists without a verified credential; no rotation attempted")
        password = secrets.token_urlsafe(48)
        dsn = f"postgresql://{ROLE}.{STAGING_PROJECT}:{quote(password, safe='')}@{host}:5432/postgres"
        build_connection(dsn)
        try:
            ssm.put_parameter(
                Name=PARAMETER, Value=dsn, Type="SecureString", Tier="Standard", Overwrite=False,
                Description="Restricted runtime connection for the Amaris Assistant staging schema only",
            )
        except ClientError as error:
            code = error.response["Error"]["Code"]
            print("Assistant runtime secret could not be stored:", code if re.fullmatch(r"[A-Za-z]+", code) else "AWS error")
            raise RuntimeError("AWS did not create the dedicated runtime secret; schema remains unchanged") from None
        print("Stored the restricted runtime credential as a staging-only SecureString.", flush=True)
    config = build_connection(dsn)
    if config["HOST"] != host:
        raise RuntimeError("AWS Assistant parameter does not match the verified staging pooler")
    return config


def migration_sql(statements, password):
    if not isinstance(statements, list) or len(statements) != 21:
        raise RuntimeError("Wrong migration statement set")
    role = ("CREATE ROLE amaris_assistant_app LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOREPLICATION NOBYPASSRLS PASSWORD '{verifier(password)}';")
    return (
        "BEGIN; SET LOCAL lock_timeout='5s'; SELECT pg_catalog.pg_advisory_xact_lock(6110270417032); "
        + GUARD + "\n" + role + "\nSET LOCAL search_path TO amaris_assistant;\n"
        + ";\n".join(statements) + ";\nCOMMIT;"
    )


def check_runtime(config, *, require_tls=True):
    args = dict(dbname=config["NAME"], host=config["HOST"], port=config["PORT"], user=config["USER"],
                password=config["PASSWORD"], **config["OPTIONS"])
    with psycopg.connect(**args) as db:
        if require_tls and not db.pgconn.ssl_in_use:
            raise RuntimeError("Assistant PostgreSQL connection did not negotiate TLS")
        with db.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SELECT current_schema(), current_user")
            if cur.fetchone() != (SCHEMA, ROLE):
                raise RuntimeError("Runtime connection did not use the exact private schema and dedicated role")
            cur.execute(
                "SELECT pg_catalog.has_schema_privilege(current_user,%s,'CREATE'), "
                "pg_catalog.has_table_privilege(current_user,%s,'SELECT'), "
                "pg_catalog.has_table_privilege(current_user,%s,'SELECT'), "
                "pg_catalog.has_table_privilege(current_user,%s,'INSERT')",
                [SCHEMA, SCHEMA+".django_migrations", SCHEMA+".assistant_history_assistantprofile",
                 SCHEMA+".assistant_history_assistantturn"],
            )
            if cur.fetchone() != (False, False, True, True):
                raise RuntimeError("Runtime permissions did not meet the explicit Assistant-only requirements")
            for table in ("assistant_history_assistantprofile", "assistant_history_assistantturn"):
                cur.execute("SELECT relrowsecurity FROM pg_catalog.pg_class WHERE oid=pg_catalog.to_regclass(%s)",
                            [f"{SCHEMA}.{table}"])
                if cur.fetchone() != (True,):
                    raise RuntimeError("Assistant row security could not be verified")
    print("Verified restricted runtime role and private Assistant schema" + (" over TLS." if require_tls else " in the isolated replay."), flush=True)


def main():
    token = os.environ.get("STAGING_MANAGEMENT_TOKEN", "")
    if not token or MIGRATION_ALIAS != "assistant_schema":
        raise RuntimeError("Protected staging management access is not configured")
    statements = json.loads(Path(sys.argv[1]).read_text())
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != AWS_ACCOUNT:
        raise RuntimeError("Wrong AWS account")
    host = target_host(token)
    state = read_state(token)
    flags = state.get("schema_present"), state.get("role_present")
    if flags not in ((True, True), (False, False)):
        raise RuntimeError("Partial staging Assistant resources exist; manual reconciliation is needed")
    absent = flags == (False, False)
    ssm = boto3.client("ssm", region_name=REGION)
    config = get_or_store_runtime_param(ssm, host, absent)
    if absent:
        request(token, "/database/query", {"query": migration_sql(statements, config["PASSWORD"]), "read_only": False})
        if read_state(token) != {"role_present": True, "schema_present": True}:
            raise RuntimeError("Could not verify migration completion from read-only database metadata")
        print("Applied the exact Assistant-only Django schema and migration ledger to staging.", flush=True)
    check_runtime(config)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, psycopg.Error, ClientError) as error:
        # Only approved runtime error text above, never a DSN, password, verifier, upstream body, or traceback.
        detail = str(error) if type(error) is RuntimeError else type(error).__name__
        print("Staging Assistant activation stopped:", detail, flush=True)
        raise SystemExit(1) from None
