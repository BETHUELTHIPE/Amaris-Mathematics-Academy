"""Capture actual schema SQL emitted by the exact tested Assistant migration.

This runs exclusively on the loopback fixture. Only schema mutations and the
Assistant migration-ledger row can be copied, never content or connection data.
"""
import json
import os
import re
import sys
from pathlib import Path

import django
import psycopg
from psycopg import ClientCursor, sql

django.setup()
from django.db import connections

from assistant_history.management.commands.prepare_assistant_postgres import prepare_connection

FIXTURE = "amaris_assistant_isolated"
SCHEMA = "amaris_assistant"
ROLE = "amaris_assistant_app"
TABLES = ("assistant_history_assistantprofile", "assistant_history_assistantturn", "django_migrations")
DDL = re.compile(r"^(?:CREATE (?:SCHEMA|TABLE|INDEX|POLICY)|ALTER TABLE|GRANT|REVOKE) ")
statements = []


def record(execute, query, params, many, context):
    result = execute(query, params, many, context)
    normalized = " ".join(query.split())
    if DDL.match(normalized) or normalized.startswith('INSERT INTO "django_migrations" '):
        if many:
            raise RuntimeError("Unexpected batch schema statement")
        with ClientCursor(context["connection"].connection) as c:
            formatted = c.mogrify(query, params)
        if not any(target in formatted for target in (*TABLES, SCHEMA)):
            raise RuntimeError("Schema statement does not reference the Assistant namespace")
        statements.append(formatted.rstrip().removesuffix(";"))
    return result


fixture = os.environ["QA_ASSISTANT_SCHEMA_URL"]
spec = psycopg.conninfo.conninfo_to_dict(fixture)
if (spec["host"], spec["dbname"], spec["user"]) != ("127.0.0.1", FIXTURE, "postgres"):
    raise RuntimeError("Schema capture only permits the fixture database")
with psycopg.connect(fixture, autocommit=True) as db:
    for role in (ROLE, "anon", "authenticated", "service_role"):
        db.execute(sql.SQL("CREATE ROLE {} NOINHERIT").format(sql.Identifier(role)))
    db.execute("ALTER ROLE amaris_assistant_app LOGIN PASSWORD 'isolated-app-only'")

with connections["assistant_schema"].execute_wrapper(record):
    prepare_connection(connections["assistant_schema"])

# Confirm the fixture's actual schema and the migration recorder.
with psycopg.connect(fixture) as db:
    rows = db.execute("SELECT app, name FROM amaris_assistant.django_migrations").fetchall()
    if rows != [("assistant_history", "0001_private_history")]:
        raise RuntimeError("Captured migration history is not Assistant-only")
    expected = {x[0] for x in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='amaris_assistant'")}
    if expected != set(TABLES):
        raise RuntimeError("Unexpected schema objects")

if not statements or len(statements) > 30:
    raise RuntimeError("Unexpected Assistant statement count")
destination = Path(sys.argv[1])
destination.write_text(json.dumps(statements))
print(f"Captured {len(statements)} Assistant-only schema statements from the exact Django migration.")
