"""Send Amaris application notices with accessible plain text and branded HTML."""

from django.core.mail import EmailMultiAlternatives

from .letterhead_layout import letterhead_html, letterhead_text


def build_email(subject, message, from_email, recipient_list, *,
                action_url="", action_label="Open Amaris", reply_to=None, bcc=None):
    mail = EmailMultiAlternatives(
        subject, letterhead_text(message), from_email, recipient_list, reply_to=reply_to, bcc=bcc
    )
    mail.attach_alternative(
        letterhead_html(subject, message, action_url=action_url, action_label=action_label), "text/html"
    )
    return mail


def send_mail(subject, message, from_email, recipient_list, *, fail_silently=False,
              action_url="", action_label="Open Amaris"):
    mail = build_email(subject, message, from_email, recipient_list,
                       action_url=action_url, action_label=action_label)
    return mail.send(fail_silently=fail_silently)
