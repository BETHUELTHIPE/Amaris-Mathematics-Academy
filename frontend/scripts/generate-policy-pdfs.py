"""Regenerate downloadable policies from the same content used by the website.

Run with the backend virtualenv's Python after installing backend/requirements.txt.
"""

import json
import sys
from html import escape
from pathlib import Path
from types import SimpleNamespace

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate

FRONTEND = Path(__file__).resolve().parents[1]
POLICIES = json.loads((FRONTEND / "lib" / "policies.json").read_text(encoding="utf-8"))
OUTPUT = FRONTEND / "public" / "policies"
OUTPUT.mkdir(parents=True, exist_ok=True)



sys.path.insert(0, str(FRONTEND.parent / "backend"))
from content.services.pdf_letterhead import HEIGHT, MARGIN, pdf_letterhead

ACADEMY = SimpleNamespace(
    site_name="Amaris Mathematics Academy",
    managing_director="Bethuel Moukangwe",
    phone="071 415 6665",
    email="bethuelmoukangwe8@gmail.com",
    address="27 Tshivhase Street, Atteridgeville, Pretoria, Gauteng, 0008",
    website_url="https://amaris-mathematics-academy.bethuelthipe.chatgpt.site",
    logo=None,
)


styles = {
    "title": ParagraphStyle("title", fontName="AmarisSans-Bold", fontSize=21, leading=27, spaceAfter=8, textColor=colors.HexColor("#07152d")),
    "meta": ParagraphStyle("meta", fontName="AmarisSans", fontSize=9, leading=14, spaceAfter=12, textColor=colors.HexColor("#60708a")),
    "intro": ParagraphStyle("intro", fontName="AmarisSans", fontSize=11, leading=17, spaceAfter=10, textColor=colors.HexColor("#263a55")),
    "heading": ParagraphStyle("heading", fontName="AmarisSans-Bold", fontSize=12, leading=16, spaceBefore=8, spaceAfter=4, keepWithNext=True, textColor=colors.HexColor("#07152d")),
    "body": ParagraphStyle("body", fontName="AmarisSans", fontSize=10, leading=14, spaceAfter=4, textColor=colors.HexColor("#34445c")),
}

for kind, policy in POLICIES.items():
    output = OUTPUT / f"{kind}-policy.pdf"
    letterhead, body_top = pdf_letterhead(
        ACADEMY, label="Policy", title=policy["title"], reference=f"{kind.upper()}-POLICY",
    )
    document = SimpleDocTemplate(
        str(output), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=HEIGHT - body_top, bottomMargin=76, invariant=1, title=policy["title"],
        author="Amaris Mathematics Academy",
    )
    story = [
        Paragraph(escape(policy["title"]), styles["title"]),
        Paragraph(f"Effective {escape(policy['effective'])}", styles["meta"]),
        Paragraph(escape(policy["intro"]), styles["intro"]),
    ]
    for section in policy["sections"]:
        story.append(Paragraph(escape(section["title"]), styles["heading"]))
        story.append(Paragraph(escape(section["body"]), styles["body"]))
    document.build(story, onFirstPage=letterhead, onLaterPages=letterhead)
    print(output)
