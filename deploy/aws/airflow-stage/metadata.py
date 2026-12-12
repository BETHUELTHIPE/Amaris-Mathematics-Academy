"""Idempotent provisioning for one dedicated Airflow metadata database.

The caller must supply a verified TLS administrator connection and persist the
runtime credential before calling provision(). This module never reads or
changes another application's schemas, role memberships or grants.
"""
from psycopg import sql
from psycopg.pq import TransactionStatus

DATABASE = "amaris_airflow_staging"
ROLE = "amaris_airflow_staging"
SCHEMA = "amaris_airflow"
MARKER = "Amaris staging Airflow metadata only: v1"


def _ident(value):
    return sql.Identifier(value)


def _read_existing(conn):
    role = conn.execute(
        "SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname = %s", (ROLE,)
    ).fetchone()
    db = conn.execute(
        "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s", (DATABASE,)
    ).fetchone()
    return role, db


def scope_is_unused(admin):
    """A missing managed runtime credential must never reset an existing login."""
    return _read_existing(admin) == (None, None)


def provision(admin, connect_admin, connect_runtime, password, progress=lambda _: None):
    if not admin.autocommit or admin.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("Provisioning requires an idle bounded admin connection")
    if admin.info.dbname != "postgres" or not 24 <= len(password) <= 128:
        raise ValueError("Wrong management database or runtime credential")
    admin.execute("SELECT pg_advisory_lock(hashtext('amaris-airflow-staging-metadata-v1'))")
    try:
        role, db = _read_existing(admin)
        progress("check existing scoped role and database")
        if (role is not None and role[0] != MARKER) or (db is not None and db[0] != MARKER):
            raise ValueError("An existing name is not marked as Airflow staging; no changes made")
        if role is not None:
            flags = admin.execute(
                """SELECT rolcanlogin, rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication,
                          EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)
                   FROM pg_roles WHERE rolname=%s""",
                (ROLE,),
            ).fetchone()
            if flags != (True, False, False):
                raise ValueError("Existing Airflow login has unexpected privileges")
        if role is None:
            progress("create restricted metadata role")
            verifier = admin.pgconn.encrypt_password(
                password.encode("utf-8"), ROLE.encode("ascii"), b"scram-sha-256"
            ).decode("ascii")
            with admin.transaction():
                admin.execute(
                    sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT "
                            "NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 12 PASSWORD {}").format(
                        _ident(ROLE), sql.Literal(verifier)
                    )
                )
                admin.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(_ident(ROLE), sql.Literal(MARKER)))
        if db is None:
            progress("create dedicated metadata database")
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(_ident(DATABASE)))
            admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(_ident(DATABASE), sql.Literal(MARKER)))
        progress("set database-local Airflow grants")
        with connect_admin(DATABASE) as dbadmin:
            if dbadmin.info.dbname != DATABASE:
                raise ValueError("Unexpected metadata database")
            owner = dbadmin.execute(
                "SELECT pg_get_userbyid(datdba)=current_user FROM pg_database WHERE datname=current_database()"
            ).fetchone()
            if owner != (True,):
                raise ValueError("The metadata database must remain owned by its provisioning account")
            dbadmin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(_ident(DATABASE)))
            dbadmin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(_ident(DATABASE), _ident(ROLE)))
            dbadmin.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
            existing = dbadmin.execute(
                "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname=%s", (SCHEMA,)
            ).fetchone()
            if existing not in (None, (ROLE,)):
                raise ValueError("Airflow metadata schema has an unexpected owner")
        # An RDS administrator can create the role but may not SET ROLE to it.
        # Give the runtime temporary CREATE only in its isolated empty database
        # so it can create its own schema, then revoke it before returning.
        progress("establish Airflow-owned private schema")
        try:
            if existing is None:
                with connect_admin(DATABASE) as dbadmin:
                    dbadmin.execute(sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(_ident(DATABASE), _ident(ROLE)))
            with connect_runtime(DATABASE) as runtime:
                if runtime.info.dbname != DATABASE:
                    raise ValueError("Wrong runtime database")
                if existing is None:
                    runtime.execute(sql.SQL("CREATE SCHEMA {}").format(_ident(SCHEMA)))
                runtime.execute(
                    sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path = {}, pg_catalog").format(
                        _ident(ROLE), _ident(DATABASE), _ident(SCHEMA)
                    )
                )
        finally:
            with connect_admin(DATABASE) as dbadmin:
                dbadmin.execute(sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(_ident(DATABASE), _ident(ROLE)))
        progress("verify least privilege and rollback test data")
        with connect_runtime(DATABASE) as runtime:
            result = runtime.execute(
                """SELECT current_user, current_schema(),
                          has_schema_privilege(current_user, 'public', 'CREATE'),
                          has_database_privilege(current_user, current_database(), 'CREATE'),
                          has_schema_privilege(current_user, current_schema(), 'CREATE')"""
            ).fetchone()
            if result != (ROLE, SCHEMA, False, False, True):
                raise ValueError("Airflow metadata least-privilege verification failed")
            with runtime.transaction(force_rollback=True):
                runtime.execute("CREATE TABLE amaris_airflow.__setup_verification (id integer)")
                runtime.execute("INSERT INTO amaris_airflow.__setup_verification VALUES (1)")
                if runtime.execute("SELECT id FROM amaris_airflow.__setup_verification").fetchone() != (1,):
                    raise ValueError("Airflow metadata read/write probe failed")
    finally:
        admin.execute("SELECT pg_advisory_unlock(hashtext('amaris-airflow-staging-metadata-v1'))")
