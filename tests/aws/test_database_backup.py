import datetime
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PATH = Path(__file__).resolve().parents[2] / "scripts/backup/database_to_s3.py"
SPEC = importlib.util.spec_from_file_location("database_to_s3", PATH)
backup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backup)

PROJECT = backup.PROJECTS["staging"]
URL = "postgresql://{user}:secret@{host}:5432/postgres"
POOLER = "aws-0-eu-north-1.pooler.supabase.com"


class DatabaseBackupTest(unittest.TestCase):
    def test_monthly_copy_only_on_the_first(self):
        self.assertEqual(
            backup.object_keys(datetime.datetime(2027, 1, 2), "staging", "7"), ["daily/2027-01-02-staging-7.dump"]
        )
        self.assertEqual(
            backup.object_keys(datetime.datetime(2027, 1, 1), "staging", "7"),
            ["daily/2027-01-01-staging-7.dump", "monthly/2027-01-01-staging-7.dump"],
        )

    def test_connection_must_be_the_named_project(self):
        for user, host in ((f"postgres.{PROJECT}", POOLER), ("postgres", f"db.{PROJECT}.supabase.co")):
            url = URL.format(user=user, host=host)
            self.assertEqual(backup.check_connection(url, PROJECT), url)
        other = backup.PROJECTS["production"]
        for user, host in ((f"postgres.{other}", POOLER), ("postgres", "db.example.com")):
            with self.assertRaises(backup.Blocked) as caught:
                backup.check_connection(URL.format(user=user, host=host), PROJECT)
            self.assertNotIn("secret", str(caught.exception))

    def test_rds_login_goes_through_the_tunnel_to_the_website_database(self):
        host = "x.abc.eu-north-1.rds.amazonaws.com"
        url = backup.tunnel_connection(f"postgresql://app:p%40ss@{host}:5432/older?sslmode=require\n")
        self.assertEqual(url, "postgresql://app:p%40ss@127.0.0.1:6543/amaris_web_staging")
        with self.assertRaises(backup.Blocked):
            backup.tunnel_connection("postgresql://app:secret@db.example.com/older")

    def test_a_backup_never_silently_loses_a_required_part(self):
        live = ["public", "auth"]
        self.assertEqual(backup.choose_schemas("production", ["auth", "public"]), live)
        self.assertEqual(backup.choose_schemas("production", ["amaris_assistant", *live]), [*live, "amaris_assistant"])
        for site in ("staging", "production"):
            with self.assertRaises(backup.Blocked):
                backup.choose_schemas(site, ["public", "amaris_assistant"])

    def test_only_a_tested_backup_of_the_same_site_counts_for_today(self):
        now = datetime.datetime(2027, 1, 2)
        s3 = MagicMock()

        def today(*names, tested="yes"):
            s3.list_objects_v2.return_value = {"Contents": [{"Key": f"daily/2027-01-02-{name}.dump"} for name in names]}
            s3.get_object_tagging.return_value = {"TagSet": [{"Key": "restore-tested", "Value": tested}]}
            return backup.saved_today(s3, "bucket", {}, "staging", now)

        self.assertTrue(today("staging-rds-6", "staging-7"))
        self.assertFalse(today("staging-rds-6"))
        self.assertFalse(today("staging-7", tested="no"))
        self.assertFalse(today())

    def test_counts_may_move_only_while_the_backup_ran(self):
        self.assertEqual(backup.compare({"a": 1, "b": 5}, {"a": 2, "b": 5}, {"a": 3, "b": 5}), (2, 7))
        with self.assertRaises(backup.Blocked):
            backup.compare({"a": 1}, {"a": 0}, {"a": 3})
        with self.assertRaises(backup.Blocked):
            backup.compare({"a": 1, "b": 1}, {"a": 1}, {"a": 1, "b": 1})
        with self.assertRaises(backup.Blocked):
            backup.compare({}, {}, {})

    def test_other_cleanup_rules_are_kept_and_ours_replaced(self):
        other = {"ID": "someone-else"}
        rules = backup.lifecycle_rules([other, {"ID": "amaris-daily-backups", "Status": "Disabled"}])
        self.assertEqual(rules, [other, *backup.RULES])
        self.assertTrue(all(rule["Filter"]["Prefix"] in ("daily/", "monthly/") for rule in backup.RULES))

    def test_database_errors_never_reach_the_public_log(self):
        with self.assertRaises(backup.Blocked) as caught:
            backup.run(
                [
                    "sh",
                    "-c",
                    "echo 'to host secret.example: permission denied for table users Key (email)=(x@y)' >&2; exit 1",
                ],
                "it",
            )
        self.assertEqual(str(caught.exception), "it failed: permission denied for table users")


if __name__ == "__main__":
    unittest.main()
