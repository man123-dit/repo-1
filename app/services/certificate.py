"""Certificate issuance: mock department call, PDF with verification QR, delivery on WhatsApp.

The PDF is clearly marked SPECIMEN: it is PoC output from dummy data, not a valid certificate.
"""
import io
import secrets
from datetime import date, datetime

from flask import current_app
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .. import bot_config as cfg
from ..bot.messaging import send
from ..extensions import db
from ..models import (Application, Certificate, Citizen, ConversationState, ExistingCertificate, Family)


def _mock_department_issue(app: Application) -> str:
    """Stands in for the department's issuance API. Returns the certificate number."""
    prefix = {"PRC": "PRC", "INC": "INC"}.get(app.service_code, "CRT")
    count = Certificate.query.count() + 1
    return f"{prefix}/MN/{datetime.utcnow():%Y}/{count:06d}"


def _draw_pdf(path, c: Citizen, app: Application, cert_no: str, verify_url: str):
    family = db.session.get(Family, c.family_id) if c.family_id else None
    title = cfg.service_name(app.service_code)
    w, h = A4
    pdf = canvas.Canvas(path, pagesize=A4)

    # Specimen watermark
    pdf.saveState()
    pdf.setFont("Helvetica-Bold", 70)
    pdf.setFillColor(colors.Color(0.85, 0.85, 0.85))
    pdf.translate(w / 2, h / 2)
    pdf.rotate(35)
    pdf.drawCentredString(0, 0, "SPECIMEN - PoC")
    pdf.restoreState()

    pdf.setStrokeColor(colors.HexColor("#26890D"))
    pdf.setLineWidth(2)
    pdf.rect(15 * mm, 15 * mm, w - 30 * mm, h - 30 * mm)

    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawCentredString(w / 2, h - 35 * mm, "e-Seba Citizen Services (PoC)")
    pdf.setFont("Helvetica-Bold", 20)
    pdf.drawCentredString(w / 2, h - 50 * mm, title)
    pdf.setFont("Helvetica", 10)
    pdf.drawCentredString(w / 2, h - 57 * mm, "Issued through proactive service delivery on WhatsApp")

    rows = [("Certificate No.", cert_no), ("Application No.", app.application_no),
            ("Name", c.name), ("Date of birth", c.dob.strftime("%d-%m-%Y") if c.dob else "-"),
            ("Address", family.address if family else "-"),
            ("Resident since", str(c.residence_since or "-"))]
    if app.service_code == "INC":
        head = db.session.get(Citizen, family.head_citizen_id) if family and family.head_citizen_id else c
        rows.append(("Annual family income", f"Rs {head.annual_income or 0:,}"))
    rows.append(("Date of issue", date.today().strftime("%d-%m-%Y")))

    y = h - 80 * mm
    for label, value in rows:
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(30 * mm, y, label)
        pdf.setFont("Helvetica", 11)
        pdf.drawString(80 * mm, y, str(value))
        y -= 9 * mm

    qr = QrCodeWidget(verify_url)
    x0, y0, x1, y1 = qr.getBounds()
    size = 40 * mm
    d = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
    d.add(qr)
    renderPDF.draw(d, pdf, w - 30 * mm - size, 30 * mm)
    pdf.setFont("Helvetica", 8)
    pdf.drawRightString(w - 30 * mm, 26 * mm, "Scan to verify")

    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(30 * mm, 30 * mm, "Generated from synthetic data for a proof of concept. Not a valid certificate.")
    pdf.showPage()
    pdf.save()


def issue(application_no: str) -> Certificate:
    app = db.session.get(Application, application_no)
    c = db.session.get(Citizen, app.citizen_id)
    base = current_app.config["PUBLIC_BASE_URL"]

    cert_no = _mock_department_issue(app)
    qr_token = secrets.token_urlsafe(10)
    file_token = secrets.token_urlsafe(16)
    buf = io.BytesIO()
    _draw_pdf(buf, c, app, cert_no, f"{base}/verify/{qr_token}")

    cert = Certificate(certificate_no=cert_no, application_no=app.application_no,
                       pdf_path=f"db:{file_token}", file_token=file_token, pdf_data=buf.getvalue(),
                       qr_token=qr_token)
    db.session.add(cert)
    app.status = "issued"
    db.session.add(ExistingCertificate(citizen_id=c.citizen_id, service_code=app.service_code,
                                       certificate_no=cert_no, issued_at=date.today(),
                                       valid_till=date(date.today().year + 1, 3, 31)
                                       if app.service_code == "INC" else None))
    db.session.commit()

    if c.whatsapp_no:
        svc_name = cfg.service_name(app.service_code)
        send(c.whatsapp_no, "document", link=f"{base}/files/{file_token}.pdf",
             filename=f"{app.service_code}_{c.citizen_id}.pdf",
             caption=cfg.text("journeys.eligible.certificate", name=c.name, service_name=svc_name,
                              certificate_no=cert_no))
        st = db.session.get(ConversationState, c.whatsapp_no)
        if st:
            st.state = "COMPLETED"
            db.session.commit()
    return cert
