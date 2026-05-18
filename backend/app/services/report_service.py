"""
report_service.py — Domain-Agnostic Report Generator
=====================================================

Converts any tabular query result (list of dicts / DataFrame) into:
  • PDF  — styled table using reportlab
  • Excel — formatted workbook using openpyxl

Design principles:
  • Zero domain knowledge — works for EMS, banking, HR, healthcare, or any
    other domain as long as the data is rows-of-dicts.
  • Title and filename are derived from the user's original query, so the
    report header always reflects what was asked.
  • Falls back to plain text if reportlab/openpyxl are not installed.

Usage (called from the /query/report endpoint):
    from app.services.report_service import report_service
    pdf_bytes = report_service.to_pdf(records, columns, title="Voters – Precinct 5")
    xlsx_bytes = report_service.to_excel(records, columns, title="County Officials")
"""

from __future__ import annotations

import io
import logging
import re
import textwrap
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ── helpers ───────────────────────────────────────────────────────────────────

def _safe_str(v: Any) -> str:
    """Convert any value to a display-safe string."""
    if v is None:
        return ""
    if isinstance(v, float):
        import math
        if math.isnan(v) or math.isinf(v):
            return ""
    return str(v)


def _col_label(col: str) -> str:
    """Make a column name human-readable: underscores → spaces, title-case."""
    return col.replace("_", " ").replace("-", " ").title()


def _infer_title(query: str) -> str:
    """
    Turn a natural-language query into a report title.
    e.g. "generate PDF of voters without signatures in precinct 5"
         → "Voters Without Signatures – Precinct 5"
    """
    # Strip common command prefixes
    q = re.sub(
        r"^\s*(generate|create|produce|export|download|give me|show me|get|make)\s+",
        "", query, flags=re.IGNORECASE
    ).strip()
    q = re.sub(r"\s*(pdf|excel|xlsx|csv|report|export)\s*", " ", q, flags=re.IGNORECASE).strip()
    q = re.sub(r"\s+", " ", q)
    # Title-case and cap length
    title = q.title()[:80]
    return title or "Query Report"


def _infer_filename(query: str, fmt: str) -> str:
    """Produce a filesystem-safe filename from the query."""
    slug = re.sub(r"[^a-z0-9]+", "_", query.lower())[:50].strip("_")
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    ext = "pdf" if fmt == "pdf" else "xlsx"
    return f"{slug}_{ts}.{ext}"


# ── PDF generation ─────────────────────────────────────────────────────────────

def _build_pdf(
    records: List[Dict],
    columns: List[str],
    title: str,
    subtitle: str = "",
    generated_at: str = "",
) -> bytes:
    """
    Render records as a styled PDF table using reportlab.
    Falls back to a plain CSV-inside-PDF if reportlab is unavailable.
    """
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            SimpleDocTemplate, Table, TableStyle, Paragraph,
            Spacer, HRFlowable,
        )
        from reportlab.lib.enums import TA_CENTER, TA_LEFT

    except ImportError:
        logger.warning("reportlab not installed — generating plain-text PDF fallback")
        return _build_pdf_plaintext(records, columns, title)

    # ── Page setup ────────────────────────────────────────────────────────────
    buf = io.BytesIO()
    num_cols = len(columns)
    # Use landscape for wide tables (>6 columns)
    pagesize = landscape(A4) if num_cols > 6 else A4
    page_w, page_h = pagesize
    margin = 15 * mm

    doc = SimpleDocTemplate(
        buf,
        pagesize=pagesize,
        leftMargin=margin, rightMargin=margin,
        topMargin=margin, bottomMargin=margin,
    )

    # ── Styles ────────────────────────────────────────────────────────────────
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontSize=16,
        leading=20,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=4,
        alignment=TA_LEFT,
    )
    sub_style = ParagraphStyle(
        "ReportSub",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#64748b"),
        spaceAfter=2,
        alignment=TA_LEFT,
    )
    cell_style = ParagraphStyle(
        "Cell",
        parent=styles["Normal"],
        fontSize=7.5,
        leading=9,
        textColor=colors.HexColor("#1e293b"),
    )
    header_style = ParagraphStyle(
        "Header",
        parent=styles["Normal"],
        fontSize=8,
        fontName="Helvetica-Bold",
        textColor=colors.white,
        leading=10,
    )

    # ── Header rows ───────────────────────────────────────────────────────────
    now = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M")
    story = [
        Paragraph(title, title_style),
        Paragraph(subtitle or f"Generated: {now}  |  Total records: {len(records):,}", sub_style),
        HRFlowable(width="100%", thickness=1, color=colors.HexColor("#e2e8f0"), spaceAfter=6),
        Spacer(1, 3),
    ]

    if not records:
        story.append(Paragraph("No records found.", styles["Normal"]))
        doc.build(story)
        return buf.getvalue()

    # ── Table data ────────────────────────────────────────────────────────────
    col_labels = [Paragraph(_col_label(c), header_style) for c in columns]
    table_data = [col_labels]
    for rec in records:
        row = [
            Paragraph(textwrap.shorten(_safe_str(rec.get(c, "")), width=60, placeholder="…"), cell_style)
            for c in columns
        ]
        table_data.append(row)

    # ── Column width distribution ─────────────────────────────────────────────
    usable_w = page_w - 2 * margin
    col_w = usable_w / num_cols

    tbl = Table(table_data, colWidths=[col_w] * num_cols, repeatRows=1)

    # ── Styling ───────────────────────────────────────────────────────────────
    HEADER_BG  = colors.HexColor("#1e40af")   # deep blue
    ROW_ALT    = colors.HexColor("#f8fafc")   # very light grey
    GRID_COLOR = colors.HexColor("#e2e8f0")

    style_cmds = [
        # Header row
        ("BACKGROUND",   (0, 0), (-1, 0),  HEADER_BG),
        ("TEXTCOLOR",    (0, 0), (-1, 0),  colors.white),
        ("FONTNAME",     (0, 0), (-1, 0),  "Helvetica-Bold"),
        ("FONTSIZE",     (0, 0), (-1, 0),  8),
        ("TOPPADDING",   (0, 0), (-1, 0),  5),
        ("BOTTOMPADDING",(0, 0), (-1, 0),  5),
        # Alternating row colours
        *[
            ("BACKGROUND", (0, i), (-1, i), ROW_ALT)
            for i in range(2, len(table_data), 2)
        ],
        # Grid
        ("GRID",         (0, 0), (-1, -1), 0.4, GRID_COLOR),
        ("ROWBACKGROUND",(0, 1), (-1, -1), colors.white),
        # Cell padding
        ("TOPPADDING",   (0, 1), (-1, -1), 3),
        ("BOTTOMPADDING",(0, 1), (-1, -1), 3),
        ("LEFTPADDING",  (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN",       (0, 0), (-1, -1), "TOP"),
    ]
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)

    # ── Footer ────────────────────────────────────────────────────────────────
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        f"Total records: <b>{len(records):,}</b>  |  Report generated at {now}",
        ParagraphStyle("Footer", parent=styles["Normal"], fontSize=7,
                       textColor=colors.HexColor("#94a3b8"), alignment=TA_LEFT)
    ))

    def _add_page_number(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#94a3b8"))
        canvas.drawRightString(page_w - margin, margin / 2, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_add_page_number, onLaterPages=_add_page_number)
    return buf.getvalue()


def _build_pdf_plaintext(records: List[Dict], columns: List[str], title: str) -> bytes:
    """Minimal fallback when reportlab is not installed — writes a text-based PDF."""
    lines = [f"REPORT: {title}", "=" * 60, ""]
    if records:
        header = "  |  ".join(_col_label(c)[:20] for c in columns)
        lines.append(header)
        lines.append("-" * len(header))
        for rec in records:
            row = "  |  ".join(_safe_str(rec.get(c, ""))[:20] for c in columns)
            lines.append(row)
    else:
        lines.append("No records found.")
    text = "\n".join(lines).encode("utf-8")
    # Wrap in a minimal PDF shell
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    buf.write(b"%%EOF\n")  # malformed but better than crashing
    return text  # return raw text bytes for the fallback


# ── Excel generation ───────────────────────────────────────────────────────────

def _build_excel(
    records: List[Dict],
    columns: List[str],
    title: str,
    subtitle: str = "",
) -> bytes:
    """
    Render records as a formatted Excel workbook using openpyxl.
    """
    try:
        import openpyxl
        from openpyxl.styles import (
            Font, PatternFill, Alignment, Border, Side, numbers as xl_numbers
        )
        from openpyxl.utils import get_column_letter
    except ImportError:
        logger.warning("openpyxl not installed — returning CSV bytes")
        return _build_csv_bytes(records, columns)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Report"

    # ── Theme colours ─────────────────────────────────────────────────────────
    HEADER_FILL = PatternFill("solid", fgColor="1E40AF")    # deep blue
    ALT_FILL    = PatternFill("solid", fgColor="F0F4FF")    # light blue-grey
    TITLE_FONT  = Font(name="Calibri", bold=True, size=14, color="1E293B")
    HEADER_FONT = Font(name="Calibri", bold=True, size=10, color="FFFFFF")
    CELL_FONT   = Font(name="Calibri", size=9, color="1E293B")
    META_FONT   = Font(name="Calibri", italic=True, size=8, color="94A3B8")
    thin_side   = Side(border_style="thin", color="E2E8F0")
    thin_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    # ── Merge & write title ───────────────────────────────────────────────────
    num_cols = max(len(columns), 1)
    end_col  = get_column_letter(num_cols)

    ws.merge_cells(f"A1:{end_col}1")
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 22

    ws.merge_cells(f"A2:{end_col}2")
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    ws["A2"] = subtitle or f"Generated: {now}  |  Records: {len(records):,}"
    ws["A2"].font = META_FONT
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 15

    # ── Header row (row 3) ────────────────────────────────────────────────────
    HEADER_ROW = 3
    for ci, col in enumerate(columns, start=1):
        cell = ws.cell(row=HEADER_ROW, column=ci, value=_col_label(col))
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = thin_border
    ws.row_dimensions[HEADER_ROW].height = 16

    # ── Data rows ─────────────────────────────────────────────────────────────
    for ri, rec in enumerate(records, start=1):
        row_idx = HEADER_ROW + ri
        fill = ALT_FILL if ri % 2 == 0 else None
        for ci, col in enumerate(columns, start=1):
            raw = rec.get(col)
            val = _safe_str(raw) if not isinstance(raw, (int, float)) else raw
            cell = ws.cell(row=row_idx, column=ci, value=val)
            cell.font = CELL_FONT
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=False)
            cell.border = thin_border
            if fill:
                cell.fill = fill

    # ── Auto-fit column widths ────────────────────────────────────────────────
    for ci, col in enumerate(columns, start=1):
        header_len = len(_col_label(col))
        max_data_len = 0
        for ri in range(1, min(len(records) + 1, 51)):  # sample first 50 rows
            row_idx = HEADER_ROW + ri
            v = ws.cell(row=row_idx, column=ci).value
            max_data_len = max(max_data_len, len(str(v or "")[:50]))
        col_width = min(max(header_len, max_data_len) + 3, 45)
        ws.column_dimensions[get_column_letter(ci)].width = col_width

    # ── Freeze header ─────────────────────────────────────────────────────────
    ws.freeze_panes = ws.cell(row=HEADER_ROW + 1, column=1)

    # ── Auto-filter ───────────────────────────────────────────────────────────
    if len(records) > 0:
        ws.auto_filter.ref = f"A{HEADER_ROW}:{end_col}{HEADER_ROW + len(records)}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_csv_bytes(records: List[Dict], columns: List[str]) -> bytes:
    """Minimal CSV fallback when openpyxl is missing."""
    import csv
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writeheader()
    w.writerows(records)
    return buf.getvalue().encode("utf-8")


# ── Public service ─────────────────────────────────────────────────────────────

class ReportService:
    """
    Domain-agnostic report generator.

    All public methods accept:
        records  – list[dict]  — query result rows
        columns  – list[str]   — column names to include (in order)
        query    – str         — original user query (used to derive title/filename)
        title    – str         — override title (optional)
        subtitle – str         — second header line (optional)
    """

    # ── PDF ───────────────────────────────────────────────────────────────────

    def to_pdf(
        self,
        records: List[Dict],
        columns: List[str],
        *,
        query: str = "",
        title: Optional[str] = None,
        subtitle: str = "",
    ) -> bytes:
        effective_title = title or _infer_title(query) or "Report"
        return _build_pdf(records, columns, effective_title, subtitle)

    # ── Excel ─────────────────────────────────────────────────────────────────

    def to_excel(
        self,
        records: List[Dict],
        columns: List[str],
        *,
        query: str = "",
        title: Optional[str] = None,
        subtitle: str = "",
    ) -> bytes:
        effective_title = title or _infer_title(query) or "Report"
        return _build_excel(records, columns, effective_title, subtitle)

    # ── Filename helpers ──────────────────────────────────────────────────────

    def filename(self, query: str, fmt: str) -> str:
        return _infer_filename(query, fmt)

    # ── Unified entry point ───────────────────────────────────────────────────

    def generate(
        self,
        records: List[Dict],
        columns: List[str],
        fmt: str,          # "pdf" | "excel"
        *,
        query: str = "",
        title: Optional[str] = None,
        subtitle: str = "",
    ) -> tuple[bytes, str, str]:
        """
        Returns (file_bytes, filename, media_type).
        Suitable for passing directly to FastAPI's Response or StreamingResponse.
        """
        fmt = fmt.lower().strip()
        if fmt in ("excel", "xlsx", "xls"):
            data = self.to_excel(records, columns, query=query, title=title, subtitle=subtitle)
            fname = self.filename(query, "excel")
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif fmt == "pdf":
            data = self.to_pdf(records, columns, query=query, title=title, subtitle=subtitle)
            fname = self.filename(query, "pdf")
            mime = "application/pdf"
        else:
            raise ValueError(f"Unsupported report format: {fmt!r}. Use 'pdf' or 'excel'.")
        return data, fname, mime


report_service = ReportService()
