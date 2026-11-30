#!/usr/bin/env python3
"""Render a tailored resume or cover letter JSON into a clean two-page PDF:
Arial, 27pt name, red section rules, 4-column skills grid, UPPERCASE role line + italic "Company | dates" line,
US Letter. Optional company logos: put PNGs in profile/logos/ named after the company in lowercase letters only
(e.g. "Acme Corp" -> profile/logos/acmecorp.png).

Usage:
  python3 render.py resume  resume.json  out.pdf
  python3 render.py cover   cover.json   out.pdf

resume.json:
{
  "name": "...", "contact": ["phone", "email"], "linkedin": "linkedin.com/in/your-handle/",
  "sections": [
    {"title": "Professional Summary", "type": "paragraph", "text": "..."},
    {"title": "Skills", "type": "grid", "items": ["a", "b", ...]},          # 4 per row ("inline" also renders as grid)
    {"title": "Experience", "type": "experience", "items": [
        {"title": "Sales Manager", "location": "Bengaluru", "company": "Acme Corp",
         "dates": "January 2025 - August 2026", "bullets": ["..."]}]},
    {"title": "Earlier Experience", "type": "compact", "items": [{"lead": "...", "text": "..."}]},
    {"title": "Education", "type": "lines", "items": ["..."]},
    {"title": "Certifications", "type": "bullets", "items": ["..."]}
  ]
}
Optional "headline" is ignored by default (no headline line under the name).

cover.json:
{"name": "...", "contact": [...], "linkedin": "...", "date": "optional", "recipient": ["optional lines"],
 "greeting": "Hi Priya,", "paragraphs": ["..."], "closing": "Best,", "signature": "Your Name"}
"""
import json
import os
import re
import subprocess
import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT_DIR = "/System/Library/Fonts/Supplemental/"
try:
    for n, f in [("Arial", "Arial.ttf"), ("ArialBold", "Arial Bold.ttf"), ("ArialItalic", "Arial Italic.ttf")]:
        pdfmetrics.registerFont(TTFont(n, FONT_DIR + f))
    REG, BOLD, ITAL = "Arial", "ArialBold", "ArialItalic"
except Exception:  # fallback if Arial is missing
    REG, BOLD, ITAL = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"

LETTER = (612, 792)
LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profile", "logos")
# Logo for a company = profile/logos/<company name, lowercase letters only>.png. Set "logo": "" on an item to hide it.
LOGOS = {os.path.splitext(f)[0]: os.path.join(LOGO_DIR, f) for f in (os.listdir(LOGO_DIR) if os.path.isdir(LOGO_DIR) else [])
         if f.lower().endswith(".png")}
INK = colors.HexColor("#222222")
GREY = colors.HexColor("#555555")
RED = colors.HexColor("#bd392b")
LINK = "#1469ba"

BODY = ParagraphStyle("body", fontName=REG, fontSize=9, leading=10.6, textColor=INK, spaceAfter=2)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=13, firstLineIndent=0, bulletIndent=1,
                        bulletFontName=REG, bulletFontSize=9, spaceAfter=2.2)
ROLE = ParagraphStyle("role", parent=BODY, fontName=BOLD, fontSize=9.6, leading=11.5, spaceBefore=7, spaceAfter=1,
                      keepWithNext=True)
COMPANY = ParagraphStyle("company", parent=BODY, fontName=ITAL, textColor=GREY, spaceAfter=5, keepWithNext=True)
HEADING = ParagraphStyle("heading", parent=BODY, fontName=BOLD, fontSize=10, spaceBefore=8, spaceAfter=3,
                         keepWithNext=True)
NAME = ParagraphStyle("name", parent=BODY, fontName=BOLD, fontSize=27, leading=32, spaceAfter=5)
LETTER_BODY = ParagraphStyle("letter", parent=BODY, fontSize=10.4, leading=14.4, spaceAfter=9)


def t(s):
    """Escape user text; allow **bold** shorthand."""
    out = escape(str(s))
    parts = out.split("**")
    return "".join(f"<b>{p}</b>" if i % 2 else p for i, p in enumerate(parts))


def header(data, story):
    story.append(Paragraph(t(data["name"]), NAME))
    contact = [c for c in data.get("contact", []) if "linkedin" not in c.lower()]
    linkedin = data.get("linkedin") or next((c for c in data.get("contact", []) if "linkedin" in c.lower()), None)
    if contact:
        story.append(Paragraph(" | ".join(t(c) for c in contact), BODY))
    if linkedin:
        href = linkedin if linkedin.startswith("http") else "https://www." + linkedin.removeprefix("www.")
        story.append(Paragraph(f'<link href="{escape(href)}" color="{LINK}">{t(linkedin)}</link>', BODY))


def section(title, story):
    story.append(Paragraph(t(title).upper(), HEADING))
    story.append(HRFlowable(width="100%", thickness=0.65, color=RED, spaceAfter=6))


def grid(items, width):
    rows = [items[i:i + 4] for i in range(0, len(items), 4)]
    rows[-1] += [""] * (4 - len(rows[-1]))
    cell = ParagraphStyle("cell", parent=BODY, fontSize=8.5, leading=10, alignment=1, spaceAfter=0)
    tbl = Table([[Paragraph(t(c), cell) for c in r] for r in rows], colWidths=[width / 4] * 4)
    tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                             ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c9c9c9")),
                             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return tbl


def build_resume(data, out):
    doc = SimpleDocTemplate(out, pagesize=LETTER, leftMargin=44, rightMargin=44, topMargin=38, bottomMargin=34,
                            title=f"{data['name']} - CV", author=data["name"])
    width = LETTER[0] - 88
    story = []
    header(data, story)
    for sec in data["sections"]:
        section(sec["title"], story)
        kind = sec["type"]
        if kind == "paragraph":
            story.append(Paragraph(t(sec["text"]), BODY))
        elif kind in ("grid", "inline"):
            story.append(grid(list(sec["items"]), width))
        elif kind == "lines":
            for line in sec["items"]:
                story.append(Paragraph(t(line), BODY))
        elif kind == "bullets":
            for b in sec["items"]:
                story.append(Paragraph(t(b), BULLET, bulletText="•"))
        elif kind == "compact":
            for it in sec["items"]:
                story.append(Paragraph(f"<b>{t(it['lead'])}</b> | {t(it['text'])}", BODY))
        elif kind == "experience":
            for it in sec["items"]:
                role = t(it["title"]).upper() + (f" | {t(it['location'])}" if it.get("location") else "")
                comp = " | ".join(t(x) for x in [it.get("company", ""), it.get("dates", "")] if x)
                logo = it["logo"] if "logo" in it else LOGOS.get(re.sub(r"[^a-z]", "", it.get("company", "").lower()))
                if logo and os.path.exists(logo):
                    comp = f'<img src="{escape(logo)}" width="10" height="10" valign="-1.5"/>&nbsp;&nbsp;' + comp
                block = [Paragraph(role, ROLE), Paragraph(comp, COMPANY)]
                block += [Paragraph(t(b), BULLET, bulletText="•") for b in it.get("bullets", [])]
                story.append(KeepTogether(block) if len(it.get("bullets", [])) <= 8 else block[0])
                if len(it.get("bullets", [])) > 8:
                    story.extend(block[1:])
        else:
            raise SystemExit(f"unknown section type: {kind}")
    doc.build(story)


def build_cover(data, out):
    doc = SimpleDocTemplate(out, pagesize=LETTER, leftMargin=60, rightMargin=60, topMargin=44, bottomMargin=44,
                            title=f"{data['name']} - Cover Letter", author=data["name"])
    story = []
    header(data, story)
    story.append(HRFlowable(width="100%", thickness=0.65, color=RED, spaceBefore=6, spaceAfter=14))
    if data.get("date"):
        story.append(Paragraph(t(data["date"]), LETTER_BODY))
    if data.get("recipient"):
        story.append(Paragraph("<br/>".join(t(r) for r in data["recipient"]), LETTER_BODY))
    story.append(Paragraph(t(data["greeting"]), LETTER_BODY))
    for p in data["paragraphs"]:
        story.append(Paragraph(t(p), LETTER_BODY))
    story.append(Spacer(1, 4))
    story.append(Paragraph(t(data.get("closing", "Best,")) + "<br/>" + t(data.get("signature", data["name"])),
                           LETTER_BODY))
    doc.build(story)


def check(out):
    info = subprocess.run(["pdfinfo", out], capture_output=True, text=True).stdout
    n = next((l.split()[-1] for l in info.splitlines() if l.startswith("Pages:")), "?")
    text = subprocess.run(["pdftotext", "-layout", out, "-"], capture_output=True, text=True).stdout
    print(f"OK {out}\npages={n} words={len(text.split())}")
    if "—" in text or "–" in text:
        print("WARN: em/en dash found in output")


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("resume", "cover"):
        print(__doc__)
        sys.exit(1)
    kind, src, out = sys.argv[1:]
    with open(src) as f:
        data = json.load(f)
    (build_resume if kind == "resume" else build_cover)(data, out)
    check(out)
