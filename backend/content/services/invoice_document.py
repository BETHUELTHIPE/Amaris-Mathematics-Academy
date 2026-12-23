"""The PDF equivalent of the academy's approved InvoiceDocument letterhead.

Every paid service uses this renderer for its email attachment and private
archive. Keep the visual system aligned with frontend/components/documents.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from typing import Literal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    LongTable,
    PageTemplate,
    Spacer,
    Table,
    TableStyle,
)

from content.models import SiteSettings
from content.services.pdf_letterhead import (
    BLUE,
    CONTENT_WIDTH,
    LINE,
    MARGIN,
    NAVY,
    _paragraph,
    pdf_letterhead,
)


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    details: tuple[str, ...]
    quantity: Decimal
    unit_price: Decimal

    @property
    def amount(self) -> Decimal:
        return self.quantity * self.unit_price


@dataclass(frozen=True)
class InvoiceDocument:
    number: str
    issue_date: str
    student_name: str
    student_email: str
    reference: str
    currency: str
    lines: tuple[InvoiceLine, ...]
    total: Decimal
    status: Literal["Paid", "Template"] = "Paid"
    payment_provider: str = "PayFast"


def _money(value: Decimal) -> str:
    return f"R {value:,.2f}"


def render_document(document: InvoiceDocument) -> bytes:
    """Render the approved A4 invoice with a repeated letterhead and footer."""
    if document.currency != "ZAR" or not document.lines or document.total < 0:
        raise ValueError("Invalid invoice currency, items or total.")
    if any(line.quantity <= 0 or line.unit_price < 0 for line in document.lines):
        raise ValueError("Invoice quantities and prices must be valid.")
    if sum((line.amount for line in document.lines), Decimal("0")) != document.total:
        raise ValueError("Invoice line items do not match its verified total.")
    site = SiteSettings.objects.first() or SiteSettings()
    letterhead, body_top = pdf_letterhead(
        site,
        label="Invoice",
        title=f"Invoice {document.number}",
        reference=document.number,
    )

    billed_to = [
        _paragraph("BILLED TO", size=8, color=BLUE, bold=True),
        Spacer(1, 8),
        _paragraph(document.student_name, size=12, color=NAVY, bold=True),
        _paragraph(document.student_email, size=8),
    ]
    metadata = Table(
        [
            [_paragraph(label, size=7.5), _paragraph(value, size=7.5, color=NAVY, bold=True, right=True)]
            for label, value in (
                ("Invoice number", document.number),
                ("Issue date", document.issue_date),
                ("Currency", document.currency),
                ("Status", "Paid - server verified" if document.status == "Paid" else "Preview - not issued"),
            )
        ],
        colWidths=[80, CONTENT_WIDTH / 2 - 80],
    )
    metadata.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    billing = Table([[billed_to, metadata]], colWidths=[CONTENT_WIDTH / 2] * 2)
    billing.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 15),
            ]
        )
    )
    rows = [
        [
            _paragraph(label, size=8, color=colors.white, bold=True, right=index > 0)
            for index, label in enumerate(("Description", "Qty", "Unit price", "Amount"))
        ]
    ]
    for line in document.lines:
        rows.append(
            [
                [
                    _paragraph(line.description, size=9, color=NAVY, bold=True),
                    Spacer(1, 4),
                    *[_paragraph(detail, size=7.5) for detail in line.details],
                ],
                _paragraph(f"{line.quantity:g}", size=8, color=NAVY, right=True),
                _paragraph(_money(line.unit_price), size=8, color=NAVY, right=True),
                _paragraph(_money(line.amount), size=8, color=NAVY, bold=True, right=True),
            ]
        )
    items = LongTable(rows, colWidths=[CONTENT_WIDTH - 195, 30, 82, 83], repeatRows=1, splitInRow=1)
    items.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
                ("TOPPADDING", (0, 0), (-1, -1), 12),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    items.setStyle(TableStyle([("LEFTPADDING", (1, 0), (1, -1), 3), ("RIGHTPADDING", (1, 0), (1, -1), 3)]))
    totals = Table(
        [
            [_paragraph("Subtotal", size=8), _paragraph(_money(document.total), size=8, right=True)],
            [_paragraph("Tax", size=7), _paragraph("Included where applicable", size=6.5, right=True)],
            [
                _paragraph("Total", size=12, color=NAVY, bold=True),
                _paragraph(_money(document.total), size=12, color=NAVY, bold=True, right=True),
            ],
        ],
        colWidths=[70, 145],
        hAlign="RIGHT",
    )
    totals.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f5f7fb")),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEABOVE", (0, 2), (-1, 2), 0.5, LINE),
            ]
        )
    )
    notes = Table(
        [
            [
                [
                    _paragraph("PAYMENT NOTE", size=8, color=BLUE, bold=True),
                    Spacer(1, 7),
                    _paragraph(
                        (
                            f"Payment verified through {document.payment_provider}. "
                            "Your invoice is linked to the verified payment reference below."
                            if document.status == "Paid"
                            else "SAMPLE - NOT ISSUED. This preview is not a payment receipt."
                        ),
                        size=7.5,
                    ),
                    Spacer(1, 7),
                    _paragraph(f"Payment reference: {document.reference}", size=7),
                ],
                [
                    _paragraph("NEED HELP?", size=8, color=colors.HexColor("#8a6000"), bold=True),
                    Spacer(1, 7),
                    _paragraph(
                        "Contact Amaris and include the invoice number shown above so we can assist you quickly.",
                        size=7.5,
                    ),
                ],
            ]
        ],
        colWidths=[CONTENT_WIDTH * 0.58, CONTENT_WIDTH * 0.42],
    )
    notes.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOX", (0, 0), (0, 0), 0.5, LINE),
                ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#fff7df")),
                ("TOPPADDING", (0, 0), (-1, -1), 12),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
            ]
        )
    )
    output = BytesIO()
    pdf = BaseDocTemplate(output, pagesize=A4, pageCompression=1, invariant=1)
    pdf.addPageTemplates(
        PageTemplate(
            id="academy-invoice",
            frames=[
                Frame(
                    MARGIN,
                    76,
                    CONTENT_WIDTH,
                    body_top - 76,
                    leftPadding=0,
                    rightPadding=0,
                    topPadding=0,
                    bottomPadding=0,
                )
            ],
            onPage=letterhead,
        )
    )
    pdf.build(
        [billing, Spacer(1, 22), items, Spacer(1, 18), KeepTogether([totals, Spacer(1, 22), notes])],
        canvasmaker=canvas.Canvas,
    )
    return output.getvalue()
