import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/watch"))
import system_watch


class SystemWatchTests(unittest.TestCase):
    def test_only_the_website_may_be_open_to_everyone(self):
        def group(first, last, address="0.0.0.0/0"):
            rule = {"IpProtocol": "tcp", "FromPort": first, "ToPort": last, "IpRanges": [{"CidrIp": address}]}
            return {"GroupId": "g", "GroupName": "n", "IpPermissions": [rule]}

        self.assertEqual(system_watch.open_ports([group(443, 443), group(22, 22, "10.0.0.0/8")]), [])
        self.assertEqual(len(system_watch.open_ports([group(22, 22), group(80, 443)])), 2)
        everything = {"IpProtocol": "-1", "Ipv6Ranges": [{"CidrIpv6": "::/0"}]}
        self.assertEqual(
            len(system_watch.open_ports([{"GroupId": "g", "GroupName": "n", "IpPermissions": [everything]}])), 1
        )

    def test_one_staging_backup_does_not_hide_that_the_other_is_missing(self):
        when = datetime.datetime(2026, 12, 25, tzinfo=datetime.UTC)
        keys = [("daily/2026-12-25-staging-rds-12.dump", when)]
        self.assertEqual(system_watch.newest_backup(keys, "staging-rds"), when)
        self.assertIsNone(system_watch.newest_backup(keys, "staging"))

    def test_log_lines_lose_addresses_and_tokens(self):
        line = system_watch.tidy("crash for thandi@example.com 27821234567 token " + "a" * 40)
        self.assertEqual(line, "crash for <email> <number> token <long>")

    def test_the_same_failing_job_is_counted_as_one(self):
        line = (
            r'{"log":"[2026-12-27 19:%s: ERROR/ForkPoolWorker-1] Task content.tasks.x[ab-%s] raised unexpected: '
            r'OSError(\"no\")\n","stream":"stderr","time":"2026-12-27T19:%s.123456789Z"}'
        )
        for minute in ("13:03", "18:03"):
            job = system_watch.failed_job(line % (minute, minute, minute))
            self.assertEqual(job, r'content.tasks.x: OSError(\"no\")')

    def test_a_failed_look_is_reported_and_the_others_still_run(self):
        def broken():
            raise RuntimeError("no access")

        watch = system_watch.Watch(None, None)
        watch.run(broken, lambda: watch.add("OK", "next", "ran"))
        self.assertEqual([row[0] for row in watch.rows], ["UNKNOWN", "OK"])


if __name__ == "__main__":
    unittest.main()
