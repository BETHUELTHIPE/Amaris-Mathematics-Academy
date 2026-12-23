"""Prepare only the loopback fixture and run the real schema migration helper."""
import os

import django
import psycopg

from assistant_history.management.commands.prepare_assistant_postgres import prepare_connection

django.setup()
from django.db import connections

url = os.environ["QA_ASSISTANT_SCHEMA_URL"]
info = psycopg.conninfo.conninfo_to_dict(url)
assert (info["host"], info["dbname"], info["user"]) == ("127.0.0.1", "amaris_assistant_isolated", "postgres")
with psycopg.connect(url, autocommit=True) as conn:
    conn.execute("CREATE ROLE amaris_assistant_app LOGIN NOINHERIT PASSWORD 'isolated-app-only'")
    for name in ("anon", "authenticated", "service_role"):
        conn.execute(psycopg.sql.SQL("CREATE ROLE {}").format(psycopg.sql.Identifier(name)))
    conn.execute("CREATE TABLE public.unrelated_booking_sentinel (label text)")
    conn.execute("INSERT INTO public.unrelated_booking_sentinel VALUES ('unchanged')")
    # Simulate Supabase-style default Data API grants in this dedicated schema.
    conn.execute("CREATE SCHEMA amaris_assistant")
    conn.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA amaris_assistant "
        "GRANT ALL ON TABLES TO anon, authenticated, service_role"
    )

prepare_connection(connections["assistant_schema"])
prepare_connection(connections["assistant_schema"])
with psycopg.connect(url) as conn:
    assert conn.execute("SELECT label FROM public.unrelated_booking_sentinel").fetchall() == [("unchanged",)]
    assert conn.execute("SELECT app, name FROM amaris_assistant.django_migrations").fetchall() == [
        ("assistant_history", "0001_private_history")
    ]
print("Assistant-only migration is repeatable; separate default connection and unrelated data unchanged.")
