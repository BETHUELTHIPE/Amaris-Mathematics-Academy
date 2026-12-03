import json
import unittest
from unittest.mock import Mock, patch

from auth_redirects import allowlist, redirect_changes, update_redirects, verify_aws_routes

RENDER = "https://old-academy.onrender.com"
ORIGIN = "https://d123example.cloudfront.net"
BASELINE = {"site_url": RENDER, "uri_allow_list": RENDER + "/**"}


class AuthRedirectTests(unittest.TestCase):
    def test_removes_only_the_render_rule_covered_by_the_current_https_origin(self):
        retained = ["https://staff.example.test/**", "https://*.onrender.com/**", RENDER + ":8443/**"]
        config = BASELINE | {"uri_allow_list": ",".join([*retained, BASELINE["uri_allow_list"]])}
        self.assertEqual(redirect_changes(config, None), {"uri_allow_list": ",".join(retained)})

    def test_redundant_cleanup_keeps_a_distinct_render_hostname(self):
        self.assertEqual(redirect_changes(BASELINE | {"site_url": "https://othersite.onrender.com"}, None), {})

    def test_cutover_replaces_the_site_and_legacy_allowlist_together(self):
        config = BASELINE | {"uri_allow_list": BASELINE["uri_allow_list"] + ",https://staff.example.test/auth"}
        patch = redirect_changes(config, ORIGIN)
        self.assertEqual(patch["site_url"], ORIGIN)
        self.assertEqual(allowlist(patch["uri_allow_list"]), [
            "https://staff.example.test/auth",
            ORIGIN + "/auth/confirm",
            ORIGIN + "/auth/callback",
            ORIGIN + "/reset-password/verify",
        ])
        self.assertEqual(redirect_changes(patch, ORIGIN), patch)

    def test_cleanup_does_not_write_site_url(self):
        api = Mock(side_effect=[BASELINE, {}, BASELINE | {"uri_allow_list": None}])
        update_redirects(api, "test", None)
        self.assertEqual(api.call_args_list[1].args[3], {"uri_allow_list": None})

    def test_cleanup_waits_for_an_accepted_update_to_propagate(self):
        final = BASELINE | {"uri_allow_list": None}
        api = Mock(side_effect=[BASELINE, {}, BASELINE, BASELINE, final])
        with patch("auth_redirects.sleep"):
            update_redirects(api, "test", None)
        self.assertEqual([call.args[0] for call in api.call_args_list], ["GET", "PATCH", "GET", "GET", "GET"])

    def test_failed_aws_verification_never_opens_production_auth_settings(self):
        api = Mock()
        with self.assertRaises(ValueError):
            update_redirects(api, "test", ORIGIN, verify=Mock(side_effect=ValueError("offline")))
        api.assert_not_called()

    def test_blank_callbacks_must_reject_the_request_on_the_production_origin(self):
        responses = {
            "/health/ready": (200, "", json.dumps({"status": "ok", "service": "amaris-student-frontend"}).encode()),
            "/login": (200, "", b"Sign in with a six-digit email code"),
            "/reset-password/verify": (200, "", b"Verify your password reset"),
            "/auth/confirm": (307, ORIGIN + "/login?error=Missing+code", b""),
            "/auth/callback": (307, "/login?error=Missing+code", b""),
        }
        verify_aws_routes(ORIGIN, get_route=lambda url: responses[url.removeprefix(ORIGIN)])
        responses["/auth/callback"] = (307, RENDER + "/login?error=Missing+code", b"")
        with self.assertRaises(ValueError):
            verify_aws_routes(ORIGIN, get_route=lambda url: responses[url.removeprefix(ORIGIN)])


if __name__ == "__main__":
    unittest.main()
