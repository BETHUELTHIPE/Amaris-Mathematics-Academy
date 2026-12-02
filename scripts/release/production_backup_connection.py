"""Prepare a protected PostgreSQL connection for the production backup runner."""

import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit


PROJECT = "epkcuseloinygkakxxdu"
PARAMETER = "/amaris/aws-production/backups/supabase-connection"
KEY_CONTEXT = b"amaris-production-backup-connection-v1"


def read_sealed_aws_connection():
    key = os.getenv("AMARIS_BACKUP_PASSPHRASE", "")
    if len(key) < 32:
        raise ValueError("The protected production backup encryption key is unavailable.")

    result = subprocess.run(
        [
            "aws", "ssm", "get-parameter", "--region", "eu-north-1", "--name", PARAMETER,
            "--with-decryption", "--query", "Parameter.{Type:Type,Value:Value}", "--output", "json",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=40,
    )
    parameter = json.loads(result.stdout)
    if parameter.get("Type") != "SecureString":
        raise ValueError("The backup connection must be stored as a SecureString.")

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        key_file = root / "connection-key"
        key_file.write_text(hmac.new(key.encode(), KEY_CONTEXT, hashlib.sha256).hexdigest(), encoding="ascii")
        decoded = subprocess.run(
            [
                "gpg", "--homedir", directory, "--batch", "--quiet", "--no-symkey-cache",
                "--pinentry-mode", "loopback", "--passphrase-file", str(key_file), "--decrypt",
            ],
            input=parameter["Value"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    return decoded.stdout


def validate_connection(value, *, dedicated):
    url = urlsplit(value)
    username = unquote(url.username or "")
    host = url.hostname or ""
    pooler = host.endswith(".pooler.supabase.com") and username.endswith(f".{PROJECT}")
    direct = host == f"db.{PROJECT}.supabase.co"
    valid = (
        url.scheme in {"postgres", "postgresql"}
        and url.path == "/postgres"
        and (pooler or direct)
        and username
        and url.password
        and not any(ord(character) < 32 for character in value)
    )
    if not valid:
        raise ValueError("The production PostgreSQL connection did not pass project validation.")
    if dedicated and not (
        pooler and username == f"amaris_backup_ro.{PROJECT}" and url.port == 5432
    ):
        raise ValueError("The AWS backup credential does not identify the dedicated session-pooler login.")


def main():
    direct = os.getenv("SUPABASE_PRODUCTION_DATABASE_URL", "").strip()
    try:
        value = direct or read_sealed_aws_connection()
        validate_connection(value, dedicated=not direct)
        os.umask(0o077)
        directory = Path(sys.argv[1])
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "db.env").open("x", encoding="utf-8") as target:
            target.write(f"SOURCE_DATABASE_URL={value}\n")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise SystemExit("The protected production backup connection could not be prepared.") from None
    print("PASS: the protected connection identifies the approved production Supabase project.")


if __name__ == "__main__":
    main()
