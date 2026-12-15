"""Synthetic lab-report PDFs for tests (no real patient data).

Page specs:
  {"kind": "text",  "lines": [...], "table": [[header...], [row...], ...]}   native text (+ optional grid table)
  {"kind": "image", "lines": [...]}   one full-page picture with the lines drawn into it, plus a
                                       "Page X of Y" text stamp - the layout of PDFsharp-flattened reports
  {"kind": "chart"}                    vector bar chart with a few text labels (native)
  {"kind": "blank"}
"""
from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def _picture(lines: list[str]) -> bytes:
    img = Image.new("RGB", (1100, 1560), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=26)
    d.rectangle([40, 40, 1060, 140], fill=(14, 90, 140))
    d.text((60, 70), "SYNTHETIC LAB  -  TEST DATA", fill="white", font=font)
    y = 190
    for ln in lines:
        d.rounded_rectangle([50, y - 8, 1050, y + 44], radius=10, outline=(200, 205, 210), width=2)
        d.text((70, y), ln, fill="black", font=font)
        y += 70
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_pdf(pages: list[dict]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    n = len(pages)
    for i, spec in enumerate(pages, start=1):
        kind = spec["kind"]
        if kind == "text":
            y = h - 60
            c.setFont("Helvetica", 11)
            for ln in spec.get("lines", []):
                c.drawString(50, y, ln)
                y -= 18
            table = spec.get("table")
            if table:
                y -= 10
                colw = [170, 90, 80, 140]
                for row in table:
                    x = 50
                    for j, cell in enumerate(row):
                        c.rect(x, y - 6, colw[j], 20)
                        c.drawString(x + 4, y, cell)
                        x += colw[j]
                    y -= 20
            c.setFont("Helvetica", 8)
            c.drawString(w - 110, 25, f"Page {i} of {n}")
        elif kind == "image":
            c.drawImage(ImageReader(io.BytesIO(_picture(spec.get("lines", [])))), 0, 0, width=w, height=h)
            c.setFont("Helvetica", 8)
            c.drawString(w - 110, 25, f"Page {i} of {n}")  # the only real text on such pages
        elif kind == "chart":
            c.setFont("Helvetica", 11)
            c.drawString(50, h - 60, "Your results at a glance (chart)")
            for k, (label, val) in enumerate([("Hb", 60), ("WBC", 120), ("PLT", 90)]):
                c.rect(80 + k * 120, 300, 60, val * 2, fill=1)
                c.drawString(80 + k * 120, 280, label)
        # blank: draw nothing
        c.showPage()
    c.save()
    return buf.getvalue()
