"""PDF evidence and durable, private storage/email delivery."""
from datetime import timedelta
from io import BytesIO
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.storage import storages
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Spacer
from content.models import SiteSettings
from content.tutor_personnel_models import TutorPersonnelRecord
from .homework_storage import copy_verified, digest, read_verified
from .invoice_document import _logo, _paragraph, _register_fonts, NAVY, GOLD
from .official_letterhead import official_letterhead_html


def agreement_version(record):
    return digest(record.body.encode("utf-8"))


def complete_record(record, signed_name):
    record.signed_name = signed_name
    record.tutor_email = record.tutor.email
    record.submitted_at = timezone.now()
    _register_fonts()
    site = SiteSettings.objects.first() or SiteSettings()
    logo = _logo(site)
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=42, rightMargin=42, topMargin=105, bottomMargin=48, title=str(record))

    def letterhead(canvas, _doc):
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, A4[1]-5, A4[0], 5, fill=1, stroke=0)
        canvas.drawImage(logo, 42, A4[1]-78, width=48, height=48, preserveAspectRatio=True, mask="auto")
        heading = _paragraph(site.site_name or "Amaris Mathematics Academy", size=15, color=NAVY, bold=True)
        heading.wrap(A4[0]-150, 48)
        heading.drawOn(canvas, 104, A4[1]-50)
        contact = _paragraph(f"{site.email} | {site.phone} | {site.website_url}", size=7)
        _, height = contact.wrap(A4[0]-150, 42)
        contact.drawOn(canvas, 104, A4[1]-57-height)
        canvas.setStrokeColor(GOLD)
        canvas.line(42, 39, A4[0]-42, 39)
        canvas.setFont("AmarisSans", 8)
        canvas.drawString(42, 25, f"Private personnel document | {record}")
        canvas.drawRightString(A4[0]-42, 25, str(canvas.getPageNumber()))
        canvas.restoreState()

    lines = [_paragraph(record.get_kind_display(), size=16, color=NAVY, bold=True), Spacer(1, 12),
             _paragraph(f"Reference: {record}"), _paragraph(f"Tutor: {record.signed_name} | {record.tutor_email}"),
             _paragraph(f"Submitted: {timezone.localtime(record.submitted_at).isoformat()}")]
    if record.start_date:
        lines.append(_paragraph(f"Requested start / effective date: {record.start_date}"))
    if record.end_date:
        lines.append(_paragraph(f"Requested end date: {record.end_date}"))
    lines.extend([Spacer(1, 14), _paragraph(record.body, size=10), Spacer(1, 18)])
    if record.kind == record.Kind.CONTRACT:
        lines.append(_paragraph("Agreement version: " + agreement_version(record)))
        lines.append(_paragraph("The verified tutor recorded electronic acceptance of the exact agreement text shown above."))
    else:
        lines.append(_paragraph("Submitted for administrator review. Not leave approval or an automatic change to employment or bookings."))
    doc.build(lines, onFirstPage=letterhead, onLaterPages=letterhead)
    data = buffer.getvalue()
    if not data.startswith(b"%PDF-") or len(data) > 2 * 1024 * 1024:
        raise ValueError("Personnel PDF could not be generated.")
    record.pdf = data
    record.sha256 = digest(data)
    record.retry_at = timezone.now()
    record.save()


def deliver_one(pk):
    with transaction.atomic():
        record = TutorPersonnelRecord.objects.select_for_update(skip_locked=True).filter(
            pk=pk, submitted_at__isnull=False, emailed_at__isnull=True, retry_at__lte=timezone.now()
        ).first()
        if not record:
            return False
        try:
            data = bytes(record.pdf)
            copy_verified(storages["tutor_personnel_primary"], record.document_key, data, record.sha256)
            record.primary_at = record.primary_at or timezone.now()
            copy_verified(storages["tutor_personnel_secondary"], record.document_key, data, record.sha256)
            record.backup_at = record.backup_at or timezone.now()
            address = settings.TUTOR_PERSONNEL_ADMIN_EMAIL
            if not address or not get_user_model().objects.filter(is_active=True, is_superuser=True, email__iexact=address).exists():
                raise ValueError("Designated active superuser mailbox required.")
            title = record.get_kind_display()
            body = [f"An approved tutor submitted a private {title.lower()}.", f"Reference: {record}", "Review the immutable PDF submission in Django Admin."]
            message = EmailMultiAlternatives(subject=f"Amaris personnel form — {record}", body="\n".join(body), to=[address])
            message.attach_alternative(official_letterhead_html(heading=title, body_lines=body, reference=str(record)), "text/html")
            message.attach(f"{record}.pdf", read_verified(storages["tutor_personnel_primary"], record.document_key, record.sha256), "application/pdf")
            if message.send(fail_silently=False) != 1:
                raise OSError("Email not accepted")
            record.emailed_at = timezone.now()
        except Exception:
            record.attempts += 1
            record.retry_at = timezone.now() + timedelta(seconds=min(3600, 60 * 2 ** min(record.attempts, 6)))
        record.save(update_fields=["primary_at", "backup_at", "emailed_at", "attempts", "retry_at"])
        return bool(record.emailed_at)
