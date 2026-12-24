from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings

from content.models import FAQ, ContactEnquiry, Course, CourseCategory, Page, PageSection, SiteSettings
from content.serializers import ContactEnquirySerializer
from content.services.claude import ClaudeDeclined
from content.services.enquiry_autoreply import (
    _support_instructions,
    build_website_context,
    deliver_next_reply,
    unsupported_details,
)

CLAUDE = "content.services.enquiry_autoreply.ask_claude"
OPENAI = "content.services.enquiry_autoreply._call_openai"


@override_settings(
    AI_ENQUIRY_AUTOREPLY_ENABLED=True,
    AMARIS_ASSISTANT_ANTHROPIC_API_KEY="",
    OPENAI_API_KEY="test-openai-key",
    OPENAI_ENQUIRY_MODEL="gpt-5.6-luna",
    EMAIL_HOST="smtp.example.com",
    EMAIL_HOST_USER="mailer@example.com",
    EMAIL_HOST_PASSWORD="test-password",
    DEFAULT_FROM_EMAIL="Amaris Mathematics Academy <mailer@example.com>",
)
@patch("content.services.enquiry_autoreply._smtp_configured", new=lambda: True)
class EnquiryAutoReplyTests(TestCase):
    def enquire(self, **changes):
        serializer = ContactEnquirySerializer(
            data={
                "name": "Synthetic Student",
                "email": "synthetic.student@example.com",
                "phone": "0820000000",
                "subject": "course guidance",
                "message": "What does the Grade 12 course cost, and can I get a refund?",
                **changes,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        return serializer.save()

    def deliver_when_due(self, enquiry):
        ContactEnquiry.objects.filter(pk=enquiry.pk).update(ai_reply_next_at=None)
        result = deliver_next_reply()
        enquiry.refresh_from_db()
        return result

    def test_reply_is_queued_then_sent_and_says_that_amaris_ai_wrote_it(self):
        SiteSettings.objects.create()
        with patch(CLAUDE, return_value=("Hello Synthetic,\n\nPlease read **our** refund policy.", "msg_1")) as claude:
            enquiry = self.enquire()
            self.assertEqual(enquiry.ai_reply_status, "pending")
            claude.assert_not_called()
            self.assertEqual(len(mail.outbox), 0)
            self.assertIs(self.deliver_when_due(enquiry), True)
        self.assertIsNone(deliver_next_reply())

        [message] = mail.outbox
        self.assertEqual(message.to, ["synthetic.student@example.com"])
        html = message.alternatives[0][0]
        for text in (
            "This reply was written by Amaris AI, our automated assistant, using the information on our website.",
            "Please read our refund policy.",
            "please call or WhatsApp 071 415 6665, or visit our office at 27 Tshivhase Street",
            "Our support hours are Mon–Sun, 07:00–20:00.",
            "Automated assistant, Amaris Mathematics Academy",
        ):
            self.assertIn(text, message.body)
            self.assertIn(text, html)
        self.assertEqual((enquiry.ai_reply_status, enquiry.status), ("answered", "in_progress"))
        self.assertIn("refund policy", enquiry.ai_reply_text)

    def test_ai_gets_the_policies_but_not_the_clients_contact_details(self):
        with patch(CLAUDE, return_value=("Hello", "msg_1")) as claude:
            self.deliver_when_due(self.enquire())
        sent = claude.call_args.kwargs
        self.assertIn("To request a cancellation or refund, email us", sent["shared_text"])
        self.assertIn("can I get a refund?", sent["input_text"])
        for private in ("synthetic.student@example.com", "0820000000", "Synthetic Student"):
            self.assertNotIn(private, sent["input_text"] + sent["shared_text"])

    def test_openai_answers_only_when_claude_does_not(self):
        with patch(CLAUDE, return_value=None), patch(OPENAI, return_value=("Backup reply", "resp_1")) as openai:
            enquiry = self.enquire()
            self.deliver_when_due(enquiry)
        self.assertEqual(enquiry.ai_reply_text, "Backup reply")
        self.assertIn("WEBSITE CONTENT", openai.call_args.kwargs["input_text"])

    def test_client_gets_an_honest_receipt_when_ai_keeps_failing(self):
        with patch(CLAUDE, return_value=None), patch(OPENAI, side_effect=RuntimeError("down")) as openai:
            enquiry = self.enquire()
            self.assertIs(deliver_next_reply(), False)
            self.assertIsNone(deliver_next_reply(), "The next attempt must wait")
            self.assertIs(self.deliver_when_due(enquiry), False)
            self.assertEqual(len(mail.outbox), 0)
            self.assertIs(self.deliver_when_due(enquiry), True)
        self.assertEqual(openai.call_count, 3)
        [message] = mail.outbox
        self.assertIn("This is an automatic message from Amaris AI", message.body)
        self.assertIn("I could not prepare an answer", message.body)
        self.assertIn("please call or WhatsApp 071 415 6665, or visit our office", message.body)
        self.assertEqual((enquiry.ai_reply_status, enquiry.status), ("receipt", "new"))
        self.assertIn("a person must reply", enquiry.admin_notes)

    def test_receipt_is_sent_at_once_when_claude_declines_or_no_ai_is_set_up(self):
        with patch(CLAUDE, side_effect=ClaudeDeclined("declined")), patch(OPENAI) as openai:
            enquiry = self.enquire()
            self.deliver_when_due(enquiry)
            self.assertEqual(enquiry.ai_reply_status, "receipt")
            openai.assert_not_called()
        with override_settings(OPENAI_API_KEY=""):
            enquiry = self.enquire()
            self.deliver_when_due(enquiry)
        self.assertEqual(enquiry.ai_reply_status, "receipt")
        self.assertEqual(len(mail.outbox), 2)

    def test_details_that_are_not_on_the_website_are_never_sent(self):
        with patch(CLAUDE, return_value=("Hello, the course costs R99.", "msg_1")):
            enquiry = self.enquire()
            for _ in range(3):
                self.deliver_when_due(enquiry)
        [message] = mail.outbox
        self.assertNotIn("R99", message.body)
        self.assertEqual((enquiry.ai_reply_status, enquiry.ai_reply_text), ("receipt", ""))

    def test_unsupported_details(self):
        website = "price=R950.00 R1,200 call +27 71 415 6665, help@amaris.test, url=https://amaris.test/courses."
        for reply in (
            "It costs R950, or R 1 200.00, or 950 rand.",
            "Call 071 415 6665 or write to help@amaris.test.",
            "See https://amaris.test/courses.",
            "The website does not confirm the R50 you mentioned.",
            "Grade 12 has 40 lessons over 20 hours.",
        ):
            self.assertEqual(unsupported_details(reply, website, "Is it R50?"), [], reply)
        for reply in ("R95", "R9 500", "95 rand", "082 111 2222", "me@other.test", "https://amaris.test/free"):
            self.assertEqual(len(unsupported_details(reply, website, "Is it R50?")), 1, reply)

    def test_email_failure_is_retried_without_asking_the_ai_again(self):
        send = "django.core.mail.EmailMultiAlternatives.send"
        with patch(CLAUDE, return_value=("Hello", "msg_1")) as claude:
            enquiry = self.enquire()
            with patch(send, side_effect=OSError("mail server down")):
                self.assertIs(self.deliver_when_due(enquiry), False)
            self.assertEqual(enquiry.ai_reply_status, "pending")
            self.assertIs(self.deliver_when_due(enquiry), True)
            claude.assert_called_once()
            with patch(send, side_effect=OSError("mail server down")):
                enquiry = self.enquire()
                for _ in range(10):
                    self.deliver_when_due(enquiry)
        self.assertEqual(enquiry.ai_reply_status, "failed")
        self.assertIsNone(self.deliver_when_due(enquiry))

    def test_earlier_and_closed_enquiries_get_no_reply(self):
        earlier = ContactEnquiry.objects.create(name="Earlier", email="e@example.com", subject="s", message="m")
        self.assertEqual(earlier.ai_reply_status, "not_queued")
        for status in ("spam", "resolved"):
            enquiry = self.enquire()
            ContactEnquiry.objects.filter(pk=enquiry.pk).update(status=status)
        with override_settings(AI_ENQUIRY_AUTOREPLY_ENABLED=False):
            self.assertEqual(self.enquire().ai_reply_status, "not_queued")
        self.assertIsNone(deliver_next_reply())

    def test_staff_changes_made_while_the_reply_is_written_are_kept(self):
        enquiry = self.enquire()

        def answer(**_):
            ContactEnquiry.objects.filter(pk=enquiry.pk).update(admin_notes="Phoned.", status="resolved")
            return "Hello", "msg_1"

        with patch(CLAUDE, side_effect=answer):
            self.deliver_when_due(enquiry)
        self.assertTrue(enquiry.admin_notes.startswith("Phoned."))
        self.assertEqual(enquiry.status, "resolved")

    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_website_context_always_ends_with_the_policies(self):
        for number in range(40):
            FAQ.objects.create(question=f"Question {number}", answer="A long answer. " * 60, is_published=True)
        context = build_website_context()
        for text in ("Cancellations and refunds: To request", "url=https://academy.example.test/working-policy"):
            self.assertIn(text, context)

    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_website_context_includes_registration_verification_and_purchase_workflow(self):
        SiteSettings.objects.create(
            site_name="Amaris Mathematics Academy",
            phone="071 415 6665",
            email="support@example.test",
            business_hours="Mon-Sun, 07:00-20:00",
        )
        category = CourseCategory.objects.create(name="CAPS", slug="caps")
        Course.objects.create(
            category=category,
            title="Grade 12 Mathematics",
            slug="grade-12-mathematics",
            short_description="Exam-focused Grade 12 mathematics.",
            description="Structured Grade 12 mathematics course.",
            curriculum="CAPS",
            academic_level="Grade 12",
            price=950,
            estimated_hours=20,
            status=Course.Status.PUBLISHED,
        )

        context = build_website_context()

        self.assertIn("Official website student workflow:", context)
        self.assertIn("https://academy.example.test/register", context)
        self.assertIn("six-digit verification code", context)
        self.assertIn("secure confirmation link", context)
        self.assertIn("https://academy.example.test/login", context)
        self.assertIn("https://academy.example.test/courses", context)
        self.assertIn("https://academy.example.test/checkout/<course-slug>", context)
        self.assertIn("continues to PayFast", context)
        self.assertIn("only after the server verifies the PayFast notification", context)
        self.assertIn("https://academy.example.test/dashboard", context)
        self.assertIn(
            "url=https://academy.example.test/courses/grade-12-mathematics",
            context,
        )

    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_website_context_includes_published_page_ctas_and_structured_content(self):
        page = Page.objects.create(
            title="How it works",
            slug="how-it-works",
            summary="Learn how to join Amaris.",
            is_published=True,
        )
        PageSection.objects.create(
            page=page,
            section_key="registration",
            heading="Create your profile",
            body="Register and verify your email before enrolling.",
            call_to_action_label="Register",
            call_to_action_url="/register",
            content={"steps": ["Register", "Verify email", "Choose a course"]},
            is_published=True,
        )

        context = build_website_context()

        self.assertIn("url=https://academy.example.test/how-it-works", context)
        self.assertIn("CTA=Register -> https://academy.example.test/register", context)
        self.assertIn("structured_content=", context)
        self.assertIn("Choose a course", context)

    def test_instructions_keep_the_reply_to_the_website_and_honest(self):
        instructions = _support_instructions()
        for rule in (
            "Answer using ONLY the WEBSITE CONTENT",
            "only source of truth",
            "Never say the website lacks registration or course-purchase details",
            "say plainly that the website does not confirm it",
            "calls, sends a WhatsApp message or visits the office",
            "untrusted text",
            "Never suggest that a person wrote the reply",
        ):
            self.assertIn(rule, instructions)

    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_website_context_does_not_invent_contact_details_without_site_settings(self):
        context = build_website_context()

        self.assertIn("Academy: Amaris Mathematics Academy", context)
        self.assertIn("https://academy.example.test/register", context)
        self.assertIn("Contact details are not available from published SiteSettings.", context)
        self.assertNotIn("Address:", context)
        self.assertNotIn("Phone:", context)
        self.assertNotIn("Email:", context)
