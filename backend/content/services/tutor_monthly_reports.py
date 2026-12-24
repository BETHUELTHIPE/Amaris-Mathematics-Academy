"""Monthly financial reports for tutors.

Each report is worked out from the tutor earnings ledger as it stood at the end of the month, then kept.
A sale counts in the month it was added to the ledger, so one added late is in the next report, never in none.
Therefore: opening balance + earned - reversed - paid = closing balance, and that is the next opening balance.
Student names never appear.
"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle

from content.models import LiveClassBooking, SiteSettings
from content.tutor_finance_models import TutorEarning, TutorMonthlyReport, TutorPayout

from .official_letterhead import official_letterhead_email
from .pdf_letterhead import CONTENT_WIDTH, HEIGHT, LINE, MARGIN, NAVY, _paragraph, pdf_letterhead

SAST = ZoneInfo("Africa/Johannesburg")
FIRST_MONTH = date(2026, 12, 1)  # No reports for months before this feature existed.
SEND_HOUR = 8  # On the 1st, South African time.
TUTOR_GROUP = "Tutors"
ZERO = Decimal("0.00")


def _next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=SAST)


def _total(amounts) -> Decimal:
    return sum(amounts, ZERO)


def _day(moment: datetime) -> str:
    return f"{timezone.localtime(moment, SAST):%d %b %Y}"


def report_figures(tutor, month: date) -> dict:
    start, end = _midnight(month), _midnight(_next_month(month))
    ledger = TutorEarning.objects.filter(tutor=tutor, currency="ZAR", created_at__lt=end).order_by("created_at", "pk")
    payouts = (
        TutorPayout.objects.filter(earning__in=ledger, state=TutorPayout.State.PAID)
        .annotate(entered_at=Coalesce("recorded_at", "confirmed_at"))
        .filter(entered_at__lt=end)
        .select_related("earning")
        .order_by("entered_at", "pk")
    )
    paid = [payout for payout in payouts if payout.entered_at >= start]
    paid_ids = {payout.earning_id for payout in payouts}

    earned, reversals, owed = [], [], []
    for row in ledger:
        # A reversed row never changes again, so its last update is when it was reversed.
        reversed_at = row.updated_at if row.state == TutorEarning.State.REVERSED else None
        reversed_by_end = reversed_at is not None and reversed_at < end
        if row.created_at >= start:
            if not reversed_by_end:
                earned.append(row)
        elif reversed_at is not None and start <= reversed_at < end:
            reversals.append(row)
        if not reversed_by_end and row.pk not in paid_ids:
            owed.append(row)

    earned_total = _total(row.tutor_amount for row in earned)
    reversed_total = _total(row.tutor_amount for row in reversals)
    paid_total = _total(payout.earning.tutor_amount for payout in paid)
    closing = _total(row.tutor_amount for row in owed)
    ready = _total(row.tutor_amount for row in owed if row.eligible_at is not None and row.eligible_at < end)

    classes = LiveClassBooking.objects.filter(
        slot__tutor=tutor, slot__starts_at__gte=start, slot__starts_at__lt=end, gateway_verified_at__isnull=False
    ).select_related("slot")
    taught = [booking for booking in classes if booking.status == LiveClassBooking.Status.COMPLETED]
    slots = {booking.slot_id: booking.slot for booking in taught}
    priced = set(
        TutorEarning.objects.filter(
            service="live_class", source_reference__in=[booking.reference for booking in taught]
        ).values_list("source_reference", flat=True)
    )
    hours = sum((slot.ends_at - slot.starts_at).total_seconds() for slot in slots.values()) / 3600
    return {
        "opening": str(closing - earned_total + reversed_total + paid_total),
        "earned": str(earned_total),
        "reversed": str(reversed_total),
        "paid": str(paid_total),
        "closing": str(closing),
        "ready": str(ready),
        "held": str(closing - ready),
        "classes_taught": len(slots),
        "hours_taught": f"{hours:g}",
        "classes_to_confirm": sum(booking.status == LiveClassBooking.Status.CONFIRMED for booking in classes),
        "classes_without_earnings": sum(booking.reference not in priced for booking in taught),
        "sales": [
            {
                "date": _day(row.payment_verified_at),
                "service": row.get_service_display(),
                "label": row.service_label,
                "gross": str(row.gross),
                "percent": str(row.tutor_percent),
                "amount": str(row.tutor_amount),
            }
            for row in earned
        ],
        "reversals": [
            {"date": _day(row.updated_at), "label": row.service_label, "amount": str(row.tutor_amount)}
            for row in reversals
        ],
        "payments": [
            {
                "date": _day(payout.confirmed_at or payout.entered_at),
                "reference": payout.provider_reference,
                "label": payout.earning.service_label,
                "amount": str(payout.earning.tutor_amount),
            }
            for payout in paid
        ],
    }


def create_due_reports(now: datetime | None = None) -> int:
    """Write the reports that are due. Safe to run at any time.

    An older month is only written if the jobs were off for all of the month after it,
    so a new tutor is not sent reports from before they joined.
    """
    now = timezone.localtime(now or timezone.now(), SAST)
    due = []
    month = FIRST_MONTH
    while now >= _midnight(_next_month(month)).replace(hour=SEND_HOUR):
        due.append(month)
        month = _next_month(month)
    written = set(TutorMonthlyReport.objects.filter(month__in=due[:-1]).values_list("month", flat=True).distinct())
    created = 0
    for month in due:
        if month in written:
            continue
        start, end = _midnight(month), _midnight(_next_month(month))
        # Someone who left the group still gets a report while Amaris owes them, or paid them that month.
        tutors = (
            get_user_model()
            .objects.filter(is_active=True, date_joined__lt=end)
            .filter(
                Q(groups__name=TUTOR_GROUP)
                | Q(tutor_earnings__state__in=[TutorEarning.State.HELD, TutorEarning.State.READY])
                | Q(tutor_earnings__payout__confirmed_at__gte=start)
                | Q(tutor_earnings__payout__recorded_at__gte=start)
            )
            .exclude(monthly_reports__month=month)
            .distinct()
        )
        for tutor in tutors:
            _, new = TutorMonthlyReport.objects.get_or_create(
                tutor=tutor, month=month, defaults={"figures": report_figures(tutor, month)}
            )
            created += new
    return created


def _rand(amount: str) -> str:
    value = Decimal(amount)
    # Non-breaking spaces keep an amount on one line.
    return f"{'-' if value < 0 else ''}R {abs(value):,.2f}".replace(",", " ").replace(" ", "\u00a0")


def _summary(figures: dict) -> list[tuple[str, str]]:
    rows = [("Owed to you at the start of the month", figures["opening"]), ("Earned this month", figures["earned"])]
    if figures["reversals"]:
        rows.append(("Refunded or cancelled sales", f"-{figures['reversed']}"))
    paid = Decimal(figures["paid"])
    rows += [
        ("Payments made to you this month", str(-paid)),
        ("Owed to you at the end of the month", figures["closing"]),
    ]
    return [(label, _rand(amount)) for label, amount in rows]


def _notes(figures: dict) -> list[str]:
    notes = [f"Classes taught: {figures['classes_taught']} ({figures['hours_taught']} hours)."]
    if figures["classes_to_confirm"]:
        notes.append(
            f"Paid class bookings still waiting for the academy to confirm: {figures['classes_to_confirm']}. "
            "They are not in the classes taught above."
        )
    if figures["classes_without_earnings"]:
        notes.append(
            f"Class bookings taught without a recorded earning: {figures['classes_without_earnings']}. "
            "Please contact the academy about your pay agreement for these."
        )
    if Decimal(figures["closing"]):
        notes.append(
            f"Of the amount owed at the end of the month, {_rand(figures['ready'])} was ready to be paid and "
            f"{_rand(figures['held'])} was still held until the work is delivered and the refund period ends."
        )
    return notes


def _table(headings: list[str], rows: list[list[str]], widths: list[float]) -> Table:
    last = len(headings) - 1
    table = Table(
        [[_paragraph(text, size=7.5, color=NAVY, bold=True, right=i == last) for i, text in enumerate(headings)]]
        + [[_paragraph(text, size=7.5, right=i == last) for i, text in enumerate(row)] for row in rows],
        colWidths=[CONTENT_WIDTH * width for width in widths],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE)]),
    )
    return table


def _tutor_name(report: TutorMonthlyReport) -> str:
    return report.tutor.get_full_name().strip() or report.tutor.get_username()


def report_filename(report: TutorMonthlyReport) -> str:
    return f"Amaris-tutor-report-{report.month:%Y-%m}.pdf"


def report_pdf(report: TutorMonthlyReport) -> bytes:
    figures = report.figures
    title = f"Tutor financial report: {report.month:%B %Y}"
    site = SiteSettings.objects.first() or SiteSettings()
    letterhead, body_top = pdf_letterhead(site, label="Report", title=title, reference=report.reference)
    story = [
        _paragraph(title, size=16, color=NAVY, bold=True),
        Spacer(1, 8),
        _paragraph(f"Tutor: {_tutor_name(report)}"),
        Spacer(1, 12),
        _table(["Summary", "Amount"], [list(row) for row in _summary(figures)], [0.7, 0.3]),
        Spacer(1, 10),
        *[_paragraph(note) for note in _notes(figures)],
    ]
    sections = [
        (
            "What you earned",
            ["Paid on", "Service", "Details", "Sale", "Your share", "You earned"],
            [
                [
                    row["date"],
                    row["service"],
                    row["label"],
                    _rand(row["gross"]),
                    f"{Decimal(row['percent']):g}%",
                    _rand(row["amount"]),
                ]
                for row in figures["sales"]
            ],
            [0.13, 0.15, 0.33, 0.14, 0.11, 0.14],
            "No earnings were added this month.",
        ),
        (
            "Refunded or cancelled sales",
            ["Date", "Details", "Taken off"],
            [[row["date"], row["label"], _rand(row["amount"])] for row in figures["reversals"]],
            [0.15, 0.65, 0.2],
            "",
        ),
        (
            "Bank payments made to you",
            ["Settled on", "Bank reference", "For", "Amount"],
            [[row["date"], row["reference"], row["label"], _rand(row["amount"])] for row in figures["payments"]],
            [0.15, 0.25, 0.4, 0.2],
            "No bank payments were recorded this month.",
        ),
    ]
    for heading, columns, rows, widths, empty in sections:
        if rows or empty:
            story += [Spacer(1, 16), _paragraph(heading, size=11, color=NAVY, bold=True), Spacer(1, 6)]
            story.append(_table(columns, rows, widths) if rows else _paragraph(empty))
    story += [
        Spacer(1, 16),
        _paragraph("Months follow South African time. A sale recorded late appears in the next report.", size=7.5),
    ]
    buffer = BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=HEIGHT - body_top,
        bottomMargin=76,
    ).build(story, onFirstPage=letterhead, onLaterPages=letterhead)
    return buffer.getvalue()


def send_report(report: TutorMonthlyReport) -> None:
    month = f"{report.month:%B %Y}"
    message = official_letterhead_email(
        subject=f"Your Amaris financial report for {month}",
        heading=f"Your financial report for {month}",
        body_lines=[
            f"Dear {_tutor_name(report)},",
            "",
            *[f"{label}: {amount}" for label, amount in _summary(report.figures)],
            "",
            *_notes(report.figures),
            "",
            "The attached PDF lists every sale and payment. You can also download it from the Earnings section "
            "of your tutor dashboard.",
            "If something looks wrong, please contact the academy.",
        ],
        reference=report.reference,
        to=[report.tutor.email],
    )
    message.attach(report_filename(report), report_pdf(report), "application/pdf")
    if message.send(fail_silently=False) != 1:
        raise OSError("The mail provider did not accept the monthly report.")
