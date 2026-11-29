from __future__ import annotations

from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from content.payfast_views import _request_ip


class PayFastRequestIpTests(SimpleTestCase):
    def request(self, forwarded=None, remote="10.0.0.9"):
        extra = {"REMOTE_ADDR": remote}
        if forwarded is not None:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded
        return APIRequestFactory().post("/api/v1/payfast/itn/", {}, **extra)

    def test_legacy_behaviour_is_unchanged_when_hops_not_configured(self):
        with patch.dict("os.environ", {}, clear=False):
            request = self.request("1.1.1.1, 197.97.145.150")
            self.assertEqual(_request_ip(request), "1.1.1.1")

    def test_configured_hops_ignore_spoofed_leading_entries(self):
        with patch.dict("os.environ", {"PAYFAST_TRUSTED_PROXY_HOPS": "1"}):
            spoofed = self.request("197.97.145.150, 203.0.113.7")
            self.assertEqual(_request_ip(spoofed), "203.0.113.7")
            genuine = self.request("197.97.145.150")
            self.assertEqual(_request_ip(genuine), "197.97.145.150")

    def test_two_trusted_hops_use_second_from_last(self):
        with patch.dict("os.environ", {"PAYFAST_TRUSTED_PROXY_HOPS": "2"}):
            request = self.request("9.9.9.9, 197.97.145.150, 10.1.1.1")
            self.assertEqual(_request_ip(request), "197.97.145.150")

    def test_falls_back_to_remote_addr_without_forwarded_header(self):
        self.assertEqual(_request_ip(self.request(remote="203.0.113.50")), "203.0.113.50")
