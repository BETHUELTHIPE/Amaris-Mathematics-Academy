"""Model HTTPS in school integration tests, including followed redirects."""

from django.test import Client


class SchoolHTTPSClient(Client):
    def request(self, **request):
        request["wsgi.url_scheme"] = "https"
        return super().request(**request)
