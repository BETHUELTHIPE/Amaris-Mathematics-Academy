"""The approved Amaris PDF header and footer shared by official documents."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, Table, TableStyle

ASSETS = Path(__file__).resolve().parents[1] / "static" / "invoice-brand"
NAVY = colors.HexColor("#07152d")
BLUE = colors.HexColor("#1f5bbd")
SLATE = colors.HexColor("#60708a")
LINE = colors.HexColor("#dce4ef")
GOLD = colors.HexColor("#ffcc66")
WIDTH, HEIGHT = A4
MARGIN = 40
CONTENT_WIDTH = WIDTH - MARGIN * 2


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    for name, filename in (("AmarisSans", "DejaVuSans.ttf"), ("AmarisSans-Bold", "DejaVuSans-Bold.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(ASSETS / filename)))
    pdfmetrics.registerFontFamily("AmarisSans", normal="AmarisSans", bold="AmarisSans-Bold")


def _paragraph(text: object, *, size: float = 9, color=SLATE, bold: bool = False, right: bool = False) -> Paragraph:
    # Model text must never be interpreted as ReportLab markup or file links.
    style = ParagraphStyle(
        "invoice",
        fontName="AmarisSans-Bold" if bold else "AmarisSans",
        fontSize=size,
        leading=size * 1.5,
        textColor=color,
        alignment=TA_RIGHT if right else 0,
        splitLongWords=True,
    )
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def _logo(site) -> ImageReader:
    if site.logo:
        try:
            with site.logo.open("rb") as logo:
                reader = ImageReader(BytesIO(logo.read()))
                reader.getSize()
                return reader
        except Exception:
            pass
    # This is the same checked-in logo used by BrandLetterhead; an empty
    # SiteSettings table must not produce an invoice without the academy logo.
    return ImageReader(str(ASSETS / "amaris-academy-icon-192.png"))


def pdf_letterhead(site, *, label: str, title: str, reference: str):
    """Return the page callback and the available starting height for an A4 document."""
    _register_fonts()
    logo = _logo(site)
    contacts = [
        _paragraph(f"Cell: {site.phone}", size=6.5),
        _paragraph(f"Email: {site.email}", size=6.5),
        _paragraph(f"Address: {site.address}", size=6.5),
        _paragraph(
            "Web:\n" + site.website_url.removeprefix("https://").removeprefix("http://").replace(".", ".\n", 1),
            size=6.5,
        ),
    ]
    contact_band = Table([contacts], colWidths=[CONTENT_WIDTH / 4] * 4)
    contact_band.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f6f8fc")),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEABOVE", (0, 0), (-1, -1), 0.5, LINE),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
            ]
        )
    )
    _, band_height = contact_band.wrap(CONTENT_WIDTH, HEIGHT)
    body_top = HEIGHT - 108 - band_height - 15

    def letterhead(page, doc):
        page.saveState()
        page.setTitle(title)
        page.setAuthor(site.site_name)
        for x, fraction, color in ((0, 0.58, NAVY), (WIDTH * 0.58, 0.24, BLUE), (WIDTH * 0.82, 0.18, GOLD)):
            page.setFillColor(color)
            page.rect(x, HEIGHT - 5, WIDTH * fraction, 5, fill=1, stroke=0)
        page.setFillColor(colors.white)
        page.setStrokeColor(LINE)
        page.roundRect(MARGIN, HEIGHT - 88, 62, 62, 10, fill=1, stroke=1)
        page.drawImage(logo, MARGIN + 5, HEIGHT - 83, width=52, height=52, preserveAspectRatio=True, mask="auto")
        heading = _paragraph(site.site_name, size=15, color=NAVY, bold=True)
        _, heading_height = heading.wrap(CONTENT_WIDTH - 145, 48)
        heading.drawOn(page, MARGIN + 76, HEIGHT - 32 - heading_height)
        tagline = _paragraph("MATHEMATICS · LEARNING · PROGRESS", size=7, color=BLUE, bold=True)
        tagline.wrap(CONTENT_WIDTH - 145, 20)
        tagline.drawOn(page, MARGIN + 76, HEIGHT - 65)
        director = _paragraph(f"Managing Director: {site.managing_director}", size=7)
        director.wrap(CONTENT_WIDTH - 145, 20)
        director.drawOn(page, MARGIN + 76, HEIGHT - 82)
        page.setFillColor(colors.HexColor("#edf3ff"))
        page.roundRect(WIDTH - MARGIN - 60, HEIGHT - 70, 60, 24, 12, fill=1, stroke=0)
        page.setFillColor(BLUE)
        page.setFont("AmarisSans-Bold", 7)
        page.drawCentredString(WIDTH - MARGIN - 30, HEIGHT - 61, label.upper())
        contact_band.drawOn(page, MARGIN, HEIGHT - 108 - band_height)
        page.setStrokeColor(GOLD)
        page.setLineWidth(1.5)
        page.line(MARGIN, 64, WIDTH - MARGIN, 64)
        footer = _paragraph(f"{site.site_name} · {site.address}", size=6.2)
        footer.wrap(CONTENT_WIDTH, 24)
        footer.drawOn(page, MARGIN, 46)
        page.setFont("AmarisSans", 6.2)
        page.setFillColor(SLATE)
        page.drawString(MARGIN, 33, f"{site.phone} · {site.email}")
        page_reference = _paragraph(f"Reference: {reference} · Page {doc.page}", size=6.2, color=NAVY, right=True)
        page_reference.wrap(CONTENT_WIDTH / 2, 24)
        page_reference.drawOn(page, WIDTH / 2, 17)
        page.drawString(MARGIN, 17, "Professional mathematics education and learner support")
        page.restoreState()

    return letterhead, body_top
