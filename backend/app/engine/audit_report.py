"""Render the checks and findings of an accounting audit as a PDF."""

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from app.engine.audit_rules import format_audit_amount
from app.schemas import AuditReportRequest


_SEVERITY = {
    "critico": ("Crítico", colors.HexColor("#B91C1C")),
    "atencao": ("Atenção", colors.HexColor("#92400E")),
    "ok": ("OK", colors.HexColor("#166534")),
}


def render_audit_report(report: AuditReportRequest) -> bytes:
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=36, rightMargin=36,
                            topMargin=36, bottomMargin=41, title="Relatório de auditoria contábil")
    styles = getSampleStyleSheet()
    navy = colors.HexColor("#172D49")
    styles["Title"].textColor = navy
    styles["Title"].alignment = 0
    body = ParagraphStyle("AuditBody", fontName="Helvetica", fontSize=9, leading=13, textColor=navy)
    heading = ParagraphStyle("AuditTableHeader", parent=body, textColor=colors.white, fontName="Helvetica-Bold")
    amount = ParagraphStyle("AuditAmount", parent=body, alignment=TA_RIGHT)

    def p(text: str, style=body) -> Paragraph:
        return Paragraph(escape(text), style)

    def status(code: str) -> Paragraph:
        label, color = _SEVERITY[code]
        return Paragraph(f'<font color="{color.hexval()}"><b>{label}</b></font>', body)

    def table(data: list, widths: list) -> LongTable:
        result = LongTable(data, colWidths=widths, repeatRows=1, splitInRow=1, hAlign="LEFT")
        result.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F5F9")]),
            ("LINEBELOW", (0, 0), (-1, -1), 0.35, colors.HexColor("#D6DFEA")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        return result

    critical = sum(f.severity == "critico" for f in report.findings)
    attention = len(report.findings) - critical
    severity = "critico" if critical else ("atencao" if attention else "ok")
    story = [p("Relatório de auditoria contábil", styles["Title"]), p(report.filename)]
    if report.title:
        story.append(p(f"Planilha {report.title}"))
    story.extend([
        Spacer(1, 8),
        status(severity),
        p(f"Críticos {critical} · Pontos de atenção {attention}"),
        p("Conferências", styles["Heading2"]),
    ])
    checks = [[p("Situação", heading), p("Regra", heading), p("Resultado", heading)]]
    checks.extend(
        [status(c.severity), p(c.rule), p(c.detail or ("Sem achados" if c.severity == "ok" else "Ver achados"))]
        for c in report.checks
    )
    story.append(table(checks, [63, 138, doc.width - 201]))
    story.append(p("Achados e sugestões de correção", styles["Heading2"]))
    if report.findings:
        rows = [[p(label, heading) for label in ("Nível", "Conta e origem", "Valor ou diferença", "Regra, achado e sugestão")]]
        for finding in report.findings:
            account = escape(finding.account)
            if finding.source:
                account += f"<br/>{escape(finding.source)}"
            detail = (f"<b>{escape(finding.rule)}</b><br/>{escape(finding.detail)}"
                      f"<br/><b>Sugestão:</b> {escape(finding.suggestion)}")
            value = format_audit_amount(finding.amount) if finding.amount is not None else "-"
            rows.append([status(finding.severity), Paragraph(account, body), p(value, amount), Paragraph(detail, body)])
        story.append(table(rows, [63, 119, 83, doc.width - 265]))
    else:
        story.append(p("Nenhum achado nas regras avaliadas."))

    def footer(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#475569"))
        canvas.drawString(36, 25, "Concilia AI | Auditoria contábil")
        canvas.drawRightString(A4[0] - 36, 25, f"Página {document.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
