from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings

from .email_letterhead import build_email, send_mail


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class TransactionalLetterheadTests(SimpleTestCase):
    def test_student_and_sponsor_fixtures_get_multipart_letterhead(self):
        for to in ("student@example.test", "sponsor@example.test"):
            self.assertEqual(send_mail("Account update", "Your account is ready.", None, [to]), 1)
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            assert isinstance(message, EmailMultiAlternatives)
            plain = message.body
            html, _mime = message.alternatives[0]
            assert isinstance(html, str)
            for part in (plain, html):
                self.assertIn("Amaris Mathematics Academy", part)
                self.assertIn("27 Tshivhase Street", part)
            self.assertIn("amaris-academy-icon-192.png", html)
            self.assertEqual(message.message().get_content_type(), "multipart/alternative")

    def test_setup_link_and_untrusted_content_are_treated_safely(self):
        url = "https://staging.example.test/schools/setup/?a=1&b=2#fixture"
        message = build_email(
            "Verify <school>", "Name <script>bad()</script>", None, ["student@example.test"], action_url=url
        )
        html = message.alternatives[0].content
        self.assertIn("a=1&amp;b=2#fixture", html)
        self.assertNotIn("<script>", html)
        unsafe = build_email("Verify", "Hello", None, ["student@example.test"], action_url="javascript:alert(1)")
        self.assertNotIn("javascript:", unsafe.alternatives[0].content)
