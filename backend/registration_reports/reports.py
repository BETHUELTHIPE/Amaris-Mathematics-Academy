"""Private registration reporting. No marketing is sent to registrants."""
import hashlib
import io
import os
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from content.models import StudentRecord, Payment, LiveClassBooking, VideoRequest, Enrollment
from .models import MarketingPermission, RegistrationReport, SalesFollowUp

TZ=ZoneInfo("Africa/Johannesburg")
MIME="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def digest_contact(channel,value):
    value=value.strip().casefold() if channel=="email" else re.sub(r"[^0-9]","",value)
    if channel=="phone" and value.startswith("0"): value="27"+value[1:]
    return hashlib.sha256(value.encode()).hexdigest()

def boundary(day):
    return datetime.combine(day,time.min,TZ)

def registration_source():
    """Read only designated signup view, never use service-role keys or list passwords."""
    dsn=os.environ.get("AMARIS_REGISTRATION_REPORT_READONLY_DSN","")
    if not dsn:
        raise RuntimeError("Authoritative registration view connection is not configured")
    with psycopg.connect(dsn,connect_timeout=8,options="-c default_transaction_read_only=on -c statement_timeout=30000",sslmode="require") as db:
        with db.cursor() as cursor:
            cursor.execute("SELECT account_id, registered_at, verified_at, first_name, last_name, email, mobile, institution, academic_level, province FROM amaris_reporting.student_registrations ORDER BY account_id")
            rows=cursor.fetchmany(100001)
    if len(rows)>100000:
        raise RuntimeError("Registration report row limit exceeded; partition before running")
    names=("id","registered","verified","first","last","email","mobile","institution","level","province")
    result=[]
    for values in rows:
        row=dict(zip(names,values,strict=True))
        row["id"]=str(row["id"])
        if not row["registered"] or not row["registered"].tzinfo: raise RuntimeError("Invalid registration timestamp")
        if str(row["email"] or "").lower().endswith(("@example.test","@example.invalid")): continue
        result.append(row)
    if len({r["id"] for r in result})!=len(result): raise RuntimeError("Registration source duplicates")
    return result

def account_exclusions(rows):
    """Conservative exclusion: any previous payment or entitlement signal, even disputed/refunded."""
    ids=[r["id"] for r in rows]
    records=StudentRecord.objects.filter(supabase_user_id__in=ids)
    suppressed=set(str(x) for x in records.filter(Q(is_active=False)|Q(churn_followups_opted_out=True)).values_list("supabase_user_id",flat=True))
    purchased=set()
    students=records.values("pk")
    for model,signal in (
        (Payment,Q(paid_at__isnull=False)|Q(gateway_verified_at__isnull=False)|Q(status__in=["paid","refunded"])),
        (LiveClassBooking,Q(paid_at__isnull=False)|Q(gateway_verified_at__isnull=False)|Q(status__in=["confirmed","completed","payment_review"])),
        (VideoRequest,Q(paid_at__isnull=False)|Q(gateway_verified_at__isnull=False)|Q(priority_paid_at__isnull=False)|Q(status__in=["queued","tutor_assigned","recording","processing","review","ready","payment_review"])),
        (Enrollment,Q(status__in=["active","completed"])),
    ):
        # Suppress even if a payment occurred after the reporting period: never promote a known purchaser.
        purchased.update(str(x) for x in model.objects.filter(student_id__in=students).filter(signal).values_list("student__supabase_user_id",flat=True))
    staff_emails={e.casefold() for e in get_user_model().objects.filter(Q(is_staff=True)|Q(is_superuser=True)|Q(groups__name__iexact="tutor")).exclude(email="").values_list("email",flat=True)}
    suppressed.update(r["id"] for r in rows if str(r["email"] or "").casefold() in staff_emails)
    if apps.is_installed("school_portal"):
        # School-uploaded learner accounts are not individual sales prospects.
        learner=apps.get_model("school_portal","LearnerEnrollment")
        emails={e.casefold() for e in learner.objects.exclude(learner_email__isnull=True).exclude(learner_email="").values_list("learner_email",flat=True)}
        suppressed.update(r["id"] for r in rows if str(r["email"] or "").casefold() in emails)
    return purchased, suppressed

def channels(rows):
    ids=[r["id"] for r in rows]
    latest={}
    for p in MarketingPermission.objects.filter(account_id__in=ids).order_by("-recorded_at","-pk").iterator():
        latest.setdefault((str(p.account_id),p.channel),p)
    out={}
    for row in rows:
        approved=[]
        if not row["verified"]: continue
        for ch,field in (("email","email"),("phone","mobile")):
            p=latest.get((row["id"],ch))
            value=str(row[field] or "")
            if not p or not p.granted or not p.adult_verified or not value or p.contact_digest!=digest_contact(ch,value):
                continue
            if ch=="email":
                try: validate_email(value)
                except ValidationError: continue
            elif not re.fullmatch(r"(?:\+27|0)[1-9][0-9]{8}",re.sub(r"[\s()-]","",value)):
                continue
            approved.append(ch)
        if approved: out[row["id"]]=approved
    return out

def create_report(kind,start,end):
    if not getattr(settings,"AMARIS_REGISTRATION_REPORT_COVERAGE_VERIFIED",False):
        raise RuntimeError("Payment/registration coverage must be reviewed and explicitly enabled")
    old=RegistrationReport.objects.filter(kind=kind,period_start=start,period_end=end).first()
    if old: return old
    rows=[r for r in registration_source() if r["registered"]<boundary(end)]
    purchased,suppressed=account_exclusions(rows)
    new=[r for r in rows if r["registered"]>=boundary(start)]
    unpaid=[r for r in (rows if kind=="weekly" else new) if r["id"] not in purchased]
    allowed=channels([r for r in unpaid if r["id"] not in suppressed])
    report, _=RegistrationReport.objects.get_or_create(kind=kind,period_start=start,period_end=end,defaults={
        "cohort_ids":[r["id"] for r in unpaid],
        "summary":{"new_registrations":len(new),"new_without_purchase_or_entitlement":sum(r["id"] not in purchased for r in new),
                   "cohort_without_purchase_or_entitlement":len(unpaid),"contactable_at_capture":len(allowed),
                   "withheld_at_capture":len(unpaid)-len(allowed)},
        "delivery_status":"pending" if kind=="weekly" else "not_due"})
    return report

def safe(value):
    # Force text in all data cells, including names starting with formula prefixes.
    return str(value or "").replace("\x00","")[:500]

def workbook(report):
    if not getattr(settings,"AMARIS_REGISTRATION_REPORT_COVERAGE_VERIFIED",False):
        raise RuntimeError("Report coverage must be verified before exporting")
    # Historical cohort stays fixed; contact details are resolved and permission checked anew.
    cohort=set(report.cohort_ids)
    rows=[r for r in registration_source() if r["id"] in cohort]
    purchased,suppressed=account_exclusions(rows)
    rows=[r for r in rows if r["id"] not in purchased|suppressed]
    allowed=channels(rows)
    latest={}
    for event in SalesFollowUp.objects.filter(account_id__in=list(allowed)).order_by("-recorded_at","-pk").iterator():
        latest.setdefault(str(event.account_id),event)
    wb=Workbook()
    summary=wb.active; summary.title="Summary"
    summary.append(["AMARIS MATHEMATICS ACADEMY","Private admin report"])
    summary.append(["Period",f"{report.period_start} to {report.period_end} (end exclusive)"])
    summary.append(["Report type",report.kind])
    summary.append(["Scope","Student registrations; known prior payments and access excluded"])
    for key,value in report.summary.items(): summary.append([key.replace("_"," ").title(),value])
    summary.append(["Currently eligible for follow-up",len(allowed)])
    summary.append(["Important","Recheck consent and payment before every contact; do not forward."])
    ws=wb.create_sheet("Approved follow-up")
    headers=["First name","Surname","Email (consented)","Cell (consented)","Registered (SAST)","Institution","Academic level","Province","Permitted channels","Follow-up status","Internal account ID","Last follow-up (SAST)"]
    ws.append(headers)
    for r in sorted(rows,key=lambda x:x["registered"],reverse=True):
        ch=allowed.get(r["id"])
        if not ch: continue
        event=latest.get(r["id"])
        values=[r["first"],r["last"],r["email"] if "email" in ch else "",r["mobile"] if "phone" in ch else "",r["registered"].astimezone(TZ).strftime("%Y-%m-%d %H:%M"),r["institution"],r["level"],r["province"],", ".join(ch),event.get_outcome_display() if event else "Not contacted",r["id"],event.recorded_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M") if event else ""]
        ws.append([safe(v) for v in values])
        for cell in ws[ws.max_row]: cell.data_type="s"
    for sheet,widths in [(summary,[46,85]),(ws,[20,20,36,22,24,36,24,22,24,28,40,26])]:
        sheet.freeze_panes="A2"
        sheet.sheet_view.showGridLines=False
        for cell in sheet[1]:
            cell.fill=PatternFill("solid",fgColor="0B2A5B")
            cell.font=Font(color="FFFFFF",bold=True)
            cell.alignment=Alignment(wrap_text=True)
        for i,w in enumerate(widths,1): sheet.column_dimensions[get_column_letter(i)].width=w
        sheet.row_dimensions[1].height=28
    ws.auto_filter.ref=ws.dimensions
    out=io.BytesIO(); wb.save(out)
    return out.getvalue()
