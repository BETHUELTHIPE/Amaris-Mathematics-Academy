"""Replay the captured, scoped management transaction on another fixture DB."""
import json
import os
import sys

import psycopg

from activate_schema import check_runtime, migration_sql

cfg = psycopg.conninfo.conninfo_to_dict(os.environ["QA_ASSISTANT_SCHEMA_URL"])
assert (cfg["host"], cfg["dbname"], cfg["user"]) == ("127.0.0.1", "amaris_assistant_isolated", "postgres")
given_pass = "second-isolated-fixture-only"
with psycopg.connect(**cfg, autocommit=True) as db:
    db.execute("ALTER ROLE amaris_assistant_app RENAME TO assistant_capture_only")
    db.execute("CREATE DATABASE assistant_replay_isolated")
replay = {**cfg, "dbname": "assistant_replay_isolated"}
with psycopg.connect(**replay, autocommit=True) as db:
    db.execute("CREATE TABLE public.booking_sentinel (state text)")
    db.execute("INSERT INTO public.booking_sentinel VALUES ('untouched')")
    with open(sys.argv[1]) as file:
        db.execute(migration_sql(json.load(file), given_pass))
    assert db.execute("SELECT state FROM public.booking_sentinel").fetchone() == ("untouched",)
    assert db.execute("SELECT app,name FROM amaris_assistant.django_migrations").fetchall() == [
        ("assistant_history", "0001_private_history")
    ]
    assert db.execute("SELECT rolpassword LIKE 'SCRAM-SHA-256%' FROM pg_authid WHERE rolname='amaris_assistant_app'").fetchone() == (True,)
check_runtime({
    "NAME": replay["dbname"], "HOST": replay["host"], "PORT": replay["port"],
    "USER": "amaris_assistant_app", "PASSWORD": given_pass,
    "OPTIONS": {"options": "-c search_path=amaris_assistant"},
}, require_tls=False)
print("Captured migration replayed in isolation without touching the public booking table.")
