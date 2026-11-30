import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location("staging_config", Path(__file__).with_name("staging-config.py"))
staging_config = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(staging_config)

PROJECT = staging_config.PROJECT
PREFIX = "/amaris/aws-staging/source"
GOOD = {
    "SUPABASE_URL": f"https://{PROJECT}.supabase.co",
    "DATABASE_URL": f"postgresql://postgres.{PROJECT}:SYNTHETIC@aws-0-eu-west-1.pooler.supabase.com:5432/postgres",
    "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_SYNTHETIC",
    "SUPABASE_S3_ACCESS_KEY_ID": "SYNTHETIC_ID",
    "SUPABASE_S3_SECRET_ACCESS_KEY": "SYNTHETIC_SECRET",
}


def completed(values, pages=1):
    items = [{"Name": f"{PREFIX}/{key}", "Value": value, "Type": "SecureString"} for key, value in values.items()]
    size = max(1, -(-len(items) // pages))
    documents = [{"Parameters": items[i:i + size]} for i in range(0, len(items), size)]
    return subprocess.CompletedProcess([], 0, stdout="\n".join(json.dumps(d) for d in documents), stderr="")


class ReadStagingSourceTests(unittest.TestCase):
    def test_reads_every_parameter_under_the_prefix_across_pages(self):
        run = mock.Mock(return_value=completed(GOOD, pages=3))
        self.assertEqual(staging_config.read_staging_source(PREFIX, run), GOOD)
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["aws", "ssm", "get-parameters-by-path"])
        self.assertIn("--with-decryption", command)
        self.assertEqual(command[command.index("--path") + 1], PREFIX)

    def test_ignores_names_that_are_not_setting_names(self):
        values = {**GOOD, "lowercase": "x", "bad-name": "y"}
        run = mock.Mock(return_value=completed(values))
        self.assertEqual(staging_config.read_staging_source(PREFIX, run), GOOD)

    def test_aws_failure_raises_without_leaking_cli_output(self):
        run = mock.Mock(return_value=subprocess.CompletedProcess([], 255, stdout="", stderr="AccessDenied SECRET-DETAIL"))
        with self.assertRaises(OSError) as raised:
            staging_config.read_staging_source(PREFIX, run)
        self.assertNotIn("SECRET-DETAIL", str(raised.exception))


class ValidateDatabaseTests(unittest.TestCase):
    def test_accepts_only_the_isolated_staging_project(self):
        staging_config.validate_database(GOOD)
        for override in (
            {"SUPABASE_URL": "https://other.supabase.co"},
            {"DATABASE_URL": "postgresql://postgres:x@db.other.supabase.co:5432/postgres"},
            {"DATABASE_URL": "postgresql://u:x@db.example.test:5432/postgres"},
            {"DATABASE_SCHEMA": "amaris"},
        ):
            with self.assertRaises(ValueError):
                staging_config.validate_database({**GOOD, **override})


class MainTests(unittest.TestCase):
    ENV = {"BACKEND_SHA": "a" * 40, "PAYFAST_SANDBOX_MERCHANT_ID": "1", "PAYFAST_SANDBOX_MERCHANT_KEY": "k",
           "PAYFAST_SANDBOX_PASSPHRASE": "p"}

    def run_main(self, values, extra_env=None):
        with tempfile.TemporaryDirectory() as directory:
            env = {**self.ENV, **(extra_env or {})}
            argv = ["staging-config.py", "16.171.164.5", directory]
            with mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.argv", argv), \
                    mock.patch.object(staging_config, "read_staging_source", return_value=values):
                staging_config.main()
            return {name: (Path(directory) / name).read_text() for name in ("backend.env", "frontend.env")}

    def test_generates_runtime_files_from_ssm_values(self):
        files = self.run_main(GOOD)
        self.assertIn(f"DATABASE_URL={GOOD['DATABASE_URL']}\n", files["backend.env"])
        self.assertIn("SUPABASE_S3_REQUIRED=true\n", files["backend.env"])
        self.assertIn("SITE_URL=https://16.171.164.5\n", files["frontend.env"])

    def test_frontend_release_sha_comes_from_the_pinned_frontend_commit(self):
        files = self.run_main(GOOD, {"FRONTEND_SHA": "b" * 40})
        self.assertIn(f"RELEASE_GIT_SHA={'b' * 40}\n", files["frontend.env"])
        self.assertIn(f"RELEASE_GIT_SHA={'a' * 40}\n", files["backend.env"])
        self.assertNotIn("RELEASE_GIT_SHA", self.run_main(GOOD)["frontend.env"])

    def test_staging_exports_every_url_the_release_code_requires(self):
        files = self.run_main(GOOD)
        for name in ("PUBLIC_SITE_URL", "PUBLIC_API_URL"):
            self.assertIn(f"{name}=https://16.171.164.5\n", files["backend.env"])
        self.assertIn("SITE_URL=https://16.171.164.5\n", files["frontend.env"])
        self.assertIn("CMS_API_URL=http://amaris-gateway:8080/api/v1\n", files["frontend.env"])

    def test_publishable_key_may_come_from_the_workflow_secret(self):
        values = {key: value for key, value in GOOD.items() if key != "SUPABASE_PUBLISHABLE_KEY"}
        files = self.run_main(values, {"STAGING_SUPABASE_PUBLISHABLE_KEY": "sb_publishable_FROM_SECRET"})
        self.assertIn("SUPABASE_PUBLISHABLE_KEY=sb_publishable_FROM_SECRET\n", files["frontend.env"])

    def test_missing_parameters_are_named_without_values(self):
        values = {key: value for key, value in GOOD.items() if key not in ("DATABASE_URL", "SUPABASE_PUBLISHABLE_KEY")}
        with self.assertRaises(SystemExit) as raised:
            self.run_main(values)
        message = str(raised.exception)
        self.assertIn("DATABASE_URL", message)
        self.assertIn("SUPABASE_PUBLISHABLE_KEY", message)
        self.assertNotIn("SYNTHETIC", message)

    def test_unreadable_ssm_stops_the_release(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.dict(os.environ, self.ENV, clear=True), \
                mock.patch("sys.argv", ["staging-config.py", "16.171.164.5", directory]), \
                mock.patch.object(staging_config, "read_staging_source", side_effect=OSError("denied")):
            with self.assertRaises(SystemExit) as raised:
                staging_config.main()
        self.assertIn("AWS SSM", str(raised.exception))

    def test_script_has_no_render_dependency(self):
        text = Path(staging_config.__file__).read_text().lower()
        for forbidden in ("render", "api.render.com", "urllib.request"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
