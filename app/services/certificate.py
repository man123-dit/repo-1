"""Certificate issuance: mock department call, PDF in the layout of the e-Seba Manipur Income and
Permanent Resident certificates, delivery on WhatsApp, and a certificate_issued record.

The PDF is built only from synthetic data and is marked SPECIMEN: it carries no state emblem,
no real officer's name and no real signature, and it is not a valid certificate.
"""
import io
import secrets
from datetime import date, datetime

from flask import current_app
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from .. import bot_config as cfg
from ..bot.messaging import send
from ..extensions import db
from ..ingestion import eseba_sync
from ..models import Application, Certificate, Citizen, ConversationState, ExistingCertificate, Family

TITLES = {"INC": "INCOME CERTIFICATE", "PRC": "PERMANENT RESIDENTIAL CERTIFICATE"}
OFFICER = "DESIGNATED OFFICER (DEMO)"

_ONES = ["", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN", "ELEVEN", "TWELVE",
         "THIRTEEN", "FOURTEEN", "FIFTEEN", "SIXTEEN", "SEVENTEEN", "EIGHTEEN", "NINETEEN"]
_TENS = ["", "", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY", "EIGHTY", "NINETY"]


def _two(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def amount_in_words(n: int) -> str:
    """Indian numbering: 250000 -> TWO LAKH FIFTY THOUSAND"""
    if n == 0:
        return "ZERO"
    parts = []
    for unit, size in (("CRORE", 10 ** 7), ("LAKH", 10 ** 5), ("THOUSAND", 10 ** 3), ("HUNDRED", 100)):
        q, n = divmod(n, size)
        if q:
            parts.append(f"{amount_in_words(q) if q >= 100 else _two(q)} {unit}")
    if n:
        parts.append(_two(n))
    return " ".join(parts)


def _financial_year_end(today: date) -> int:
    """Last completed financial year, as on the e-Seba sample (issued Nov 2026 -> 31st March, 2026)."""
    return today.year if today.month > 3 else today.year - 1


def _mock_department_issue(app: Application) -> str:
    """Stands in for the department's issuance API. Returns the certificate number."""
    prefix = {"PRC": "PRC", "INC": "INC"}.get(app.service_code, "CRT")
    count = Certificate.query.count() + 1
    return f"{prefix}/MN/{datetime.utcnow():%Y}/{count:06d}"


def _qr(pdf, url, x, y, size):
    qr = QrCodeWidget(url)
    x0, y0, x1, y1 = qr.getBounds()
    d = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
    d.add(qr)
    renderPDF.draw(d, pdf, x, y)


def _photo_placeholder(pdf, x, y, w, h):
    pdf.setStrokeColor(colors.HexColor("#9AA5B1"))
    pdf.setFillColor(colors.HexColor("#EEF1F4"))
    pdf.rect(x, y, w, h, fill=1, stroke=1)
    pdf.setFillColor(colors.HexColor("#B8C2CC"))
    pdf.circle(x + w / 2, y + h * 0.62, w * 0.2, fill=1, stroke=0)
    pdf.ellipse(x + w * 0.18, y, x + w * 0.82, y + h * 0.42, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#5F6B77"))
    pdf.setFont("Helvetica", 6.5)
    pdf.drawCentredString(x + w / 2, y + 2 * mm, "PHOTO (SYNTHETIC)")
    pdf.setFillColor(colors.black)
    pdf.setStrokeColor(colors.black)


def draw_certificate(out, service_code: str, data: dict, verify_url: str):
    """data: name, relation (S/O, D/O), father, house_no, locality, po, ps, subdivision, district,
    occupation, income, application_no, issue_date, pronoun."""
    w, h = A4
    pdf = canvas.Canvas(out, pagesize=A4)
    pdf.setTitle(f"{TITLES[service_code].title()} - SPECIMEN")

    # Specimen watermark in place of the state emblem
    pdf.saveState()
    pdf.setFont("Helvetica-Bold", 54)
    pdf.setFillColor(colors.Color(0.88, 0.88, 0.88))
    pdf.translate(w / 2, h / 2 + 20 * mm)
    pdf.rotate(32)
    pdf.drawCentredString(0, 0, "SPECIMEN - PoC")
    pdf.restoreState()

    pdf.setStrokeColor(colors.black)
    pdf.setLineWidth(0.8)
    pdf.rect(8 * mm, 8 * mm, w - 16 * mm, h - 16 * mm)

    # Header
    top = h - 40 * mm
    pdf.setFillColor(colors.black)
    pdf.setFont("Helvetica-Bold", 11.5)
    for i, line in enumerate(["GOVERNMENT OF MANIPUR", "OFFICE OF THE SUB DIVISIONAL OFFICER",
                              f"SDO {data['subdivision'].upper()}, {data['district'].upper()} DISTRICT"]):
        pdf.drawCentredString(w / 2, top - i * 5.2 * mm, line)
    pdf.setFont("Helvetica-Bold", 14.5)
    pdf.drawCentredString(w / 2, top - 16.5 * mm, TITLES[service_code])

    # Application number and photo
    pdf.setFont("Helvetica", 11)
    y = top - 31 * mm
    pdf.drawString(20 * mm, y, "Application No. ")
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(20 * mm + pdf.stringWidth("Application No. ", "Helvetica", 11), y, data["application_no"])
    _photo_placeholder(pdf, w - 48 * mm, y - 32 * mm, 30 * mm, 36 * mm)

    # Body
    b = lambda s: f"<b>{s}</b>"  # noqa: E731
    income_str = f"{data['income']}/-"
    if service_code == "INC":
        text = (f"This is to certify that the annual Income of {data['title']} {b(data['name'])} {data['relation']} "
                f"{b(data['father'])}, of House No. {data['house_no']}, Village/Town/Locality {b(data['locality'])}, "
                f"within {b('SDO ' + data['subdivision'])} Sub-Division under Police Station {b(data['ps'])} in "
                f"{b(data['district'])} District of Manipur State by occupation {b(data['occupation'].upper())} is "
                f"Rs. {b(income_str)} ( Rupees {b(amount_in_words(data['income']))} ) approximately for the "
                f"year ending 31st March, {b(str(data['fy_end']))}.")
    else:
        text = (f"This is to certify that {data['title']} {b(data['name'])} {data['relation']} {b(data['father'])}, "
                f"is a Permanent Resident of Manipur State residing at House No. {data['house_no']}, "
                f"{b(data['locality'])}, Post Office {b(data['po'])}, Police Station {b(data['ps'])}, "
                f"{b('SDO ' + data['subdivision'])} Sub-Division, {b(data['district'])} District in Manipur.")
    style = ParagraphStyle("body", fontName="Helvetica", fontSize=11, leading=16, alignment=TA_LEFT)
    para = Paragraph(text, style)
    pw, ph = para.wrap(w - 40 * mm, 200 * mm)
    body_top = y - 45 * mm
    para.drawOn(pdf, 20 * mm, body_top - ph)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(20 * mm, body_top - ph - 9 * mm, f"{data['pronoun']} is not related to me.")

    # Place, date and signatory
    yb = body_top - ph - 26 * mm
    pdf.drawString(20 * mm, yb, "Place : ")
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(20 * mm + pdf.stringWidth("Place : ", "Helvetica", 11), yb, f"SDO {data['subdivision'].upper()}")
    pdf.setFont("Helvetica", 11)
    pdf.drawString(20 * mm, yb - 7 * mm, "Date : ")
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(20 * mm + pdf.stringWidth("Date : ", "Helvetica", 11), yb - 7 * mm,
                   data["issue_date"].strftime("%d-%m-%Y"))
    sx = w / 2 + 12 * mm
    pdf.setFont("Helvetica", 10.5)
    pdf.drawString(sx, yb, "Signed by :")
    pdf.setFont("Helvetica-Bold", 8.5)
    pdf.drawString(sx, yb - 6 * mm, OFFICER)
    pdf.drawString(sx, yb - 10 * mm, f"SDO, SDO {data['subdivision'].upper()}")

    # Verification QR and signature panel
    _qr(pdf, verify_url, 20 * mm, yb - 52 * mm, 36 * mm)
    pdf.setStrokeColor(colors.HexColor("#9AA5B1"))
    pdf.rect(sx - 2 * mm, yb - 52 * mm, 72 * mm, 26 * mm)
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(sx, yb - 32 * mm, "Specimen signature panel")
    pdf.setFont("Helvetica", 7.5)
    for i, line in enumerate(["Digitally signed (PoC specimen, no signature applied)",
                              f"Date: {datetime.now():%Y.%m.%d %H:%M:%S}",
                              f"Reason : {TITLES[service_code].title()}", "Location : Manipur"]):
        pdf.drawString(sx, yb - 37 * mm - i * 3.6 * mm, line)

    # Footer
    pdf.setStrokeColor(colors.black)
    pdf.line(8 * mm, 22 * mm, w - 8 * mm, 22 * mm)
    pdf.setFont("Helvetica", 7.5)
    pdf.drawCentredString(w / 2, 17 * mm, "Specimen generated from synthetic data by the e-Seba proactive service "
                                          "delivery proof of concept. Not a valid certificate.")
    pdf.drawCentredString(w / 2, 13 * mm, f"To verify this PoC certificate, scan the QR code or open {verify_url}")
    pdf.showPage()
    pdf.save()


def _certificate_data(c: Citizen, app: Application) -> dict:
    prof = eseba_sync.citizen_profile(c.citizen_id)
    es = prof.get("es")
    family = db.session.get(Family, c.family_id) if c.family_id else None
    male = c.gender == "M"
    data = {
        "title": "Mr." if male else "Ms.", "relation": "S/O" if male else "D/O", "pronoun": "He" if male else "She",
        "name": c.name.upper(), "father": (es.father_name if es and es.father_name else "-").upper(),
        "house_no": es.house_no if es else "-", "locality": (es.permanent_address_line if es else "").upper(),
        "po": (es.permanent_po if es else "").upper(), "ps": (es.permanent_ps if es else "").upper(),
        "subdivision": prof.get("subdivision") or "Lamphel", "district": prof.get("district") or
        (family.district if family else "Imphal West"), "subdivision_id": prof.get("subdivision_id"),
        "occupation": prof.get("occupation") or c.occupation or "-",
        "income": prof.get("yearly_income") or c.annual_income or 0,
        "application_no": app.application_no, "issue_date": date.today(),
        "fy_end": _financial_year_end(date.today()),
    }
    if app.service_code == "INC" and c.whatsapp_no:
        # Income confirmed or corrected by the citizen on WhatsApp
        st = db.session.get(ConversationState, c.whatsapp_no)
        declared = (st.context or {}).get("declared_income") if st else None
        if declared:
            data["income"] = int(declared)
    return data


def issue(application_no: str) -> Certificate:
    app = db.session.get(Application, application_no)
    c = db.session.get(Citizen, app.citizen_id)
    base = current_app.config["PUBLIC_BASE_URL"]

    cert_no = _mock_department_issue(app)
    qr_token = secrets.token_urlsafe(10)
    file_token = secrets.token_urlsafe(16)
    data = _certificate_data(c, app)
    buf = io.BytesIO()
    draw_certificate(buf, app.service_code, data, f"{base}/verify/{qr_token}")

    cert = Certificate(certificate_no=cert_no, application_no=app.application_no,
                       pdf_path=f"db:{file_token}", file_token=file_token, pdf_data=buf.getvalue(),
                       qr_token=qr_token)
    db.session.add(cert)
    app.status = "issued"
    valid_till = date(data["fy_end"] + 1, 3, 31) if app.service_code == "INC" else None
    db.session.add(ExistingCertificate(citizen_id=c.citizen_id, service_code=app.service_code,
                                       certificate_no=cert_no, issued_at=date.today(), valid_till=valid_till))
    db.session.commit()

    # Keep the e-Seba source table current (certificate_issued)
    eseba_sync.record_certificate(c.citizen_id, app.service_code, app.application_no, cert_no, date.today(),
                                  valid_till, office_id=data["subdivision_id"],
                                  income=data["income"] if app.service_code == "INC" else None,
                                  occupation=data["occupation"] if app.service_code == "INC" else None,
                                  amount_words=amount_in_words(data["income"]) if app.service_code == "INC" else None,
                                  financial_year=f"{data['fy_end'] - 1}-{data['fy_end']}")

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
