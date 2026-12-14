from datetime import timedelta
from html import escape
from urllib.parse import urlsplit
from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone
from .models import RegistrationReport
from .reports import create_report, workbook, TZ, MIME

def authorized_recipient():
    email=settings.AMARIS_REGISTRATION_REPORT_ADMIN_EMAIL.strip()
    if not email or not get_user_model().objects.filter(email__iexact=email,is_active=True,is_superuser=True,is_staff=True).exists():
        raise RuntimeError("Configure an authorized active Django superuser mailbox")
    return email

def deliver(report):
    recipient=authorized_recipient()
    url=settings.AMARIS_REGISTRATION_REPORT_ADMIN_URL.rstrip("/")
    parsed=urlsplit(url)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError("Configure the private HTTPS Django admin origin")
    # Build before claiming SMTP delivery. The archive is always available to authorized admins.
    raw=workbook(report)
    if len(raw)>8*1024*1024: raise RuntimeError("Workbook too large for email; use the private archive")
    with transaction.atomic():
        row=RegistrationReport.objects.select_for_update().get(pk=report.pk)
        if row.delivery_status!="pending": return False
        row.delivery_status="sending"; row.recipient=recipient
        row.save(update_fields=["delivery_status","recipient"])
    try:
        link=f"{url}/admin/registration_reports/registrationreport/{report.pk}/change/"
        subject=f"Amaris | Friday registration conversion report — {report.period_end}"
        body=("Amaris Mathematics Academy\nPrivate and confidential — authorized admin only.\n\n"
              f"Reporting period: {report.period_start} to {report.period_end} (end exclusive).\n"
              f"New registrations: {report.summary['new_registrations']}.\n"
              f"New registrations without recorded purchase or entitlement: {report.summary['new_without_purchase_or_entitlement']}.\n"
              "The attached Excel workbook contains contact details only for verified adult accounts with current channel-specific permission. "
              "Before each follow-up, download a fresh report and recheck payment and consent. Do not forward the workbook.\n"
              f"Private admin archive: {link}")
        msg=EmailMultiAlternatives(subject,body,to=[recipient])
        msg.attach_alternative('<div style="font-family:Arial;border:1px solid #dce4ef;padding:20px"><h1 style="color:#0b2a5b">Amaris Mathematics Academy</h1><p>'+escape(body).replace("\n","<br>")+'</p></div>',"text/html")
        msg.attach(f"Amaris_Unpaid_Registrations_{report.period_end}.xlsx",raw,MIME)
        if msg.send(fail_silently=False)!=1: raise RuntimeError("SMTP acceptance not confirmed")
    except Exception:
        RegistrationReport.objects.filter(pk=report.pk,delivery_status="sending").update(delivery_status="uncertain")
        raise
    RegistrationReport.objects.filter(pk=report.pk,delivery_status="sending").update(delivery_status="sent",smtp_accepted_at=timezone.now())
    return True

@shared_task(ignore_result=True)
def run_registration_reports():
    if not settings.AMARIS_REGISTRATION_REPORTS_ENABLED: return {"enabled":False}
    # The first occurrence after 08:00 SAST captures each period once.
    now=timezone.now().astimezone(TZ)
    today=now.date()
    if now.hour<8: return {"due":False}
    # Friday reports run on Friday only; monthly capture runs on the first.
    if today.day==1:
        prior=(today-timedelta(days=1)).replace(day=1)
        create_report("monthly",prior,today)
    if today.weekday()==4:
        report=create_report("weekly",today-timedelta(days=7),today)
        if report.delivery_status=="pending": deliver(report)
    # Remove old identifier-bearing archives, keep consent evidence independently.
    RegistrationReport.objects.filter(period_end__lt=today-timedelta(days=365)).delete()
    return {"enabled":True}
