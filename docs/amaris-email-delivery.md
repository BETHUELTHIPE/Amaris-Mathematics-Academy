# Amaris website email delivery

## Scope

The candidate adds a shared Amaris letterhead to selected Django transactional
emails (institution verification, learner setup, upload notices, course
payment confirmation and enquiry replies), to the staging AWS CSV notice, and
to the repository's Supabase confirmation/login templates. It preserves OTP
and setup link variables and does not configure live mail providers. The school
sponsor route in this candidate displays a private web receipt; it does not
send a sponsor receipt email. A shared renderer test using a synthetic sponsor
address tests formatting, not a sponsor payment or receipt workflow.

Customer-facing mail should use branded multipart sending through an
authenticated provider. SNS is suitable for operational alerts and cannot
substitute for a branded HTML email; the CSV archive candidate gives SNS a
plain-text Amaris header and gives the SES attachment message HTML plus text.

## Release gate for a domain Amaris owns

1. Confirm authority over a domain or sending subdomain. Do not send from a
   Gmail From address through SES. In Stockholm, create and verify the Amaris
   SES domain identity only after approval for that DNS change.
2. Publish and verify SES Easy DKIM and an aligned custom MAIL FROM with
   the required SPF and MX records. Publish/validate DMARC and monitor
   its reports before any policy change. Use an Amaris-domain visible From and
   an approved support Reply-To. Never overwrite unrelated DNS.
3. Check SES sandbox sending restrictions; use verified synthetic mailboxes
   until sending access is appropriate and separately approved. Configure
   verified sender settings consistently for Django, workers and Supabase
   Auth. Keep SNS as an internal alert route.
4. Monitor sends, delivery, hard bounces and complaints without keeping
   message bodies or unnecessary personal data in logs. Suppress hard bounces
   and complaints. Keep opt-in marketing separate from transactional email.
5. Test actual account verification/login, course purchase and receipt,
   reminders, sponsor communications that exist, and the S3 archive notice
   with approved synthetic recipients. Check matching MIME parts, links,
   attachments, SPF/DKIM/DMARC alignment and actual folder placement on Gmail
   and Outlook. A provider acceptance or delivery event is not Inbox proof.

Providers decide folder placement; no configuration can guarantee that all
clients always receive mail in the Inbox. Nothing here approves sending to
real learners or sponsors, DNS writes, or a production deployment.

- [Google sender guidelines](https://support.google.com/mail/answer/81126)
- [AWS SES identities](https://docs.aws.amazon.com/ses/latest/dg/creating-identities.html)
- [AWS SES custom MAIL FROM](https://docs.aws.amazon.com/ses/latest/dg/mail-from.html)
