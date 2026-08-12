"""export_utils.py — turn an EstimateResult into downloadable Excel / PDF."""
import io

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet


def export_to_excel(result) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "BOQ"

    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws.append([f"Project: {result.project.project_name}"])
    ws.append([f"Location: {result.project.location or '-'}"])
    ws.append([f"Built-up area: {result.project.built_up_area_sqft:,.0f} sqft"
               f"  |  Floors: {result.project.num_floors}"])
    ws.append([])

    headers = ["Category", "Material", "Unit", "Quantity", "Unit Rate", "Amount", "Basis"]
    ws.append(headers)
    for col_idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=5, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    row = 6
    for li in result.line_items:
        ws.append([li.category, li.material, li.unit, li.quantity, li.unit_rate, li.amount, li.coeff_basis])
        row += 1

    ws.append([])
    row += 1
    summary_rows = [
        ("Material & Labour Subtotal", result.material_labour_subtotal),
        (f"Contractor Margin ({result.overheads.get('contractor_margin_pct', 0)}%)", result.contractor_margin),
        (f"Contingency ({result.overheads.get('contingency_pct', 0)}%)", result.contingency),
        ("Pre-tax Total", result.pre_tax_total),
        (f"GST ({result.overheads.get('gst_pct', 0)}%)", result.gst),
        ("GRAND TOTAL", result.grand_total),
        ("Cost per sqft (BUA)", result.cost_per_sqft),
    ]
    for label, val in summary_rows:
        ws.append(["", "", "", "", "", label, val])

    widths = [22, 26, 10, 12, 12, 14, 40]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def export_to_pdf(result) -> io.BytesIO:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                             topMargin=15 * mm, bottomMargin=15 * mm,
                             leftMargin=15 * mm, rightMargin=15 * mm)
    styles = getSampleStyleSheet()
    elements = []

    elements.append(Paragraph(f"<b>{result.project.project_name}</b> — Construction Cost Estimate", styles["Title"]))
    elements.append(Paragraph(
        f"Location: {result.project.location or '-'} &nbsp;|&nbsp; "
        f"Floors: {result.project.num_floors} &nbsp;|&nbsp; "
        f"Built-up area: {result.project.built_up_area_sqft:,.0f} sqft",
        styles["Normal"]))
    elements.append(Spacer(1, 10))

    for category, subtotal in result.category_subtotals().items():
        elements.append(Paragraph(f"<b>{category}</b> — Subtotal: {result.currency} {subtotal:,.2f}", styles["Heading3"]))
        rows = [["Material", "Unit", "Qty", "Rate", "Amount"]]
        for li in result.line_items:
            if li.category != category:
                continue
            rows.append([li.material, li.unit, f"{li.quantity:,.2f}", f"{li.unit_rate:,.2f}", f"{li.amount:,.2f}"])
        table = Table(rows, colWidths=[130, 45, 60, 60, 70])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 8))

    elements.append(Spacer(1, 10))
    summary_rows = [
        ["Material & Labour Subtotal", f"{result.currency} {result.material_labour_subtotal:,.2f}"],
        [f"Contractor Margin ({result.overheads.get('contractor_margin_pct', 0)}%)", f"{result.currency} {result.contractor_margin:,.2f}"],
        [f"Contingency ({result.overheads.get('contingency_pct', 0)}%)", f"{result.currency} {result.contingency:,.2f}"],
        ["Pre-tax Total", f"{result.currency} {result.pre_tax_total:,.2f}"],
        [f"GST ({result.overheads.get('gst_pct', 0)}%)", f"{result.currency} {result.gst:,.2f}"],
        ["GRAND TOTAL", f"{result.currency} {result.grand_total:,.2f}"],
        ["Cost per sqft (BUA)", f"{result.currency} {result.cost_per_sqft:,.2f}"],
    ]
    summary_table = Table(summary_rows, colWidths=[260, 130])
    summary_table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("LINEABOVE", (0, -2), (-1, -2), 1, colors.black),
        ("FONTNAME", (0, -2), (-1, -2), "Helvetica-Bold"),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 14))
    elements.append(Paragraph(
        "Disclaimer: rates and consumption coefficients are indicative "
        "thumb-rule estimates (see rates.json). Validate against local "
        "supplier quotes and a structural BOQ before using for budgeting.",
        styles["Italic"]))

    doc.build(elements)
    buf.seek(0)
    return buf
