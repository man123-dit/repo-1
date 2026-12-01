"""Applications made in the chat: the auto-filled form, submission, officer actions, the
acknowledgement receipt and the certificate. Reads and writes the shared e-Seba tables."""
import io
import secrets
from datetime import date, datetime

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from ..eseba_models import (EsApplicationSubmission, EsAttachment, EsCertificateIssued, EsCitizen, EsDistrict,
                            EsIncomeDetail, EsSubdivision)
from ..extensions import db
from ..models import CitizenDocument, EsebaRegistration, ExistingCertificate
from ..services import certificate as cert_draw
from . import catalog
from .models import AssistApplication, AssistDocument, AssistEvent

# Domicile uses the Permanent Resident wording with its own title
cert_draw.TITLES.setdefault("DOM", "DOMICILE CERTIFICATE")

STATUS_LABELS = {"draft": "Draft", "under_review": "Under review", "returned": "Returned for correction",
                 "issued": "Certificate issued", "rejected": "Rejected"}


# ---------------- citizen lookup ----------------
def citizen_by_wa(wa_id: str) -> EsCitizen | None:
    return EsCitizen.query.filter_by(mobile_number=wa_id[-10:]).order_by(EsCitizen.citizen_id).first()


def demo_aadhaar(es: EsCitizen) -> str:
    """Dummy 12-digit Aadhaar for the demo (no real Aadhaar is held)."""
    return f"9999{es.citizen_id:08d}"[-12:]


def mask_aadhaar(num: str) -> str:
    return "XXXX XXXX " + num[-4:]


def is_registered(es: EsCitizen) -> bool:
    return bool(es.username)


def register(es: EsCitizen, marital_status: str | None) -> str:
    """Create the e-Seba account (same record the portal uses) and mark it in the citizen view."""
    if not es.username:
        es.username, es.password_hash, es.type = f"user{es.citizen_id}", "otp-login", "portal_user"
    if marital_status:
        es.marital_status = marital_status
    if not EsebaRegistration.query.filter_by(citizen_id=es.manipur_citizen_id).first():
        db.session.add(EsebaRegistration(citizen_id=es.manipur_citizen_id, eseba_user_id=es.username))
    db.session.commit()
    return es.username


def _age(dob):
    if not dob:
        return None
    t = date.today()
    return t.year - dob.year - ((t.month, t.day) < (dob.month, dob.day))


def profile(es: EsCitizen) -> dict:
    sub = db.session.get(EsSubdivision, es.permanent_subdivision_id) if es.permanent_subdivision_id else None
    dist = db.session.get(EsDistrict, es.permanent_district_id) if es.permanent_district_id else None
    inc = (EsIncomeDetail.query.filter_by(citizen_id=es.citizen_id)
           .order_by(EsIncomeDetail.income_id.desc()).first())
    if not inc and es.household_id:
        # Income of the head of the household
        head = EsCitizen.query.filter_by(household_id=es.household_id, other_field1="head").first()
        inc = (EsIncomeDetail.query.filter_by(citizen_id=head.citizen_id).first() if head else None)
    sub_ids = [s.app_submission_id for s in EsApplicationSubmission.query.filter_by(citizen_id=es.citizen_id)]
    on_record = {a.document_type for a in EsAttachment.query.filter(
        EsAttachment.app_submission_id.in_(sub_ids), EsAttachment.is_active.isnot(False))} if sub_ids else set()
    return {
        "name": es.full_name, "father": es.father_name or "", "mother": es.mother_name or "",
        "gender": es.gender or "", "dob": es.date_of_birth.strftime("%d-%m-%Y") if es.date_of_birth else "",
        "age": _age(es.date_of_birth), "marital": es.marital_status or "", "mobile": es.mobile_number,
        "house_no": es.house_no or "", "locality": es.permanent_address_line or "", "po": es.permanent_po or "",
        "ps": es.permanent_ps or "", "pincode": es.permanent_pincode or "",
        "subdivision": sub.subdivision_name if sub else "", "subdivision_id": sub.subdivision_id if sub else None,
        "district": dist.district_name if dist else "", "district_id": dist.district_id if dist else None,
        "epic": es.epic_no or "", "occupation": (inc.occupation if inc else "") or "",
        "income": int(inc.yearly_income) if inc and inc.yearly_income else 0,
        "docs_on_record": sorted(on_record),
    }


# ---------------- drafts and the form ----------------
def _next_number(service_code: str) -> str:
    prefix = catalog.APP_PREFIX[service_code]
    today = datetime.now().strftime("%Y%m%d")
    n = AssistApplication.query.filter(AssistApplication.application_no.like(f"{prefix}/{today}%")).count() + 1
    return f"{prefix}/{today}{n:03d}"


def check_can_apply(es: EsCitizen, service_code: str) -> str | None:
    """Returns a reason the citizen cannot apply now, or None."""
    codes = catalog.SAME_SERVICE.get(service_code, [service_code])   # Domicile and PRC count as one
    open_app = AssistApplication.query.filter(
        AssistApplication.citizen_id == es.manipur_citizen_id, AssistApplication.service_code.in_(codes),
        AssistApplication.status.in_(["under_review", "returned"])).first()
    if open_app:
        return (f"You already have an application for this service ({open_app.application_no}) that is "
                f"{STATUS_LABELS[open_app.status].lower()}.")
    year_start = datetime(date.today().year, 1, 1)
    used = AssistApplication.query.filter(
        AssistApplication.citizen_id == es.manipur_citizen_id, AssistApplication.service_code.in_(codes),
        AssistApplication.submitted_at >= year_start).count()
    if used >= catalog.MAX_PER_YEAR:
        return (f"The Revenue Department allows at most {catalog.MAX_PER_YEAR} applications per service in a "
                f"calendar year, and this limit has been reached.")
    return None


def new_draft(es: EsCitizen, wa_id: str, service_code: str) -> AssistApplication:
    # Re-use an unfinished draft for the same service
    draft = AssistApplication.query.filter_by(citizen_id=es.manipur_citizen_id, service_code=service_code,
                                              status="draft").first()
    if draft:
        return draft
    p = profile(es)
    form = {"purpose": "", "serial_no": "", "income": p["income"] or "", "occupation": p["occupation"],
            "birth_place": "Manipur"}
    app = AssistApplication(application_no=_next_number(service_code), citizen_id=es.manipur_citizen_id,
                            wa_id=wa_id, service_code=service_code, status="draft", form=form,
                            office=f"SDO {p['subdivision']}" if p["subdivision"] else "SDO")
    db.session.add(app)
    db.session.add(AssistEvent(application_no=app.application_no, event="draft_created", actor="citizen"))
    db.session.commit()
    return app


def required_docs(service_code: str, age) -> list[str]:
    docs = list(catalog.REQUIRED_DOCS[service_code])
    if "voter_id" in docs and (age or 0) < 18:
        docs.remove("voter_id")
    return docs


def form_view(app: AssistApplication) -> dict:
    """Everything the form card shows; editable=True marks the fields the citizen fills in."""
    es = EsCitizen.query.filter_by(manipur_citizen_id=app.citizen_id).first()
    p = profile(es)
    f = app.form or {}
    editable = app.status in ("draft", "returned")
    returned_fields = app.returned_fields or []
    fld = lambda key, label, value, edit=False, kind="text", options=None: {  # noqa: E731
        "key": key, "label": label, "value": value, "editable": editable and edit
        and (app.status == "draft" or key in returned_fields), "type": kind, "options": options or [], "input": edit,
        "flag": key in returned_fields}
    # Layout follows the e-Seba portal form: Personal → Address → Domicile/Income → Attachment details.
    svc = app.service_code
    inc = svc == "INC"
    salutation = "Mr." if p["gender"] == "Male" else "Ms." if p["gender"] == "Female" else "None"
    personal = [fld("salutation", "Salutation", salutation),
                fld("name", "Applicant Name (Income Holder Name)" if inc else "Applicant Name", p["name"]),
                fld("relationship", "Relationship with Applicant", "Father"),
                fld("father", "Father's Name", p["father"]),
                fld("gender", "Gender", p["gender"]),
                fld("mobile", "Mobile No", "******" + p["mobile"][-4:]),
                fld("submitted_by", "Application Submitted by", "Self")]
    if inc:
        personal.append(fld("dob", "Date of Birth", p["dob"]))
    address = [fld("district", "District", p["district"]), fld("sub", "Sub-Division", p["subdivision"]),
               fld("locality", "Address / Locality", p["locality"]), fld("house", "House / Door No", p["house_no"]),
               fld("pin", "Pin Code", p["pincode"]), fld("po", "Post Office", p["po"]),
               fld("ps", "Police Station", p["ps"])]
    purposes = catalog.PURPOSES[svc]
    sections = [{"step": 1, "title": "Personal Details", "fields": personal},
                {"step": 2, "title": "Permanent Address", "fields": address}]
    if inc:
        sections.append({"step": 3, "title": "Occupation Details", "fields": [
            fld("purpose", "Reason for Income Certificate", f.get("purpose", ""), True, "select", purposes),
            fld("occupation", "Occupation of Applicant", f.get("occupation", ""), True),
            fld("income", "Yearly Income from Occupation (Digits Only)", f.get("income", ""), True, "number")]})
    else:
        kind = "Domicile" if svc == "DOM" else "Permanent Resident"
        sections.append({"step": 3, "title": f"{kind} Details", "fields": [
            fld("epic", "EPIC No. (if issued)", p["epic"]),
            fld("serial_no", "Serial Number in Electoral Roll", f.get("serial_no", ""), True),
            fld("purpose", f"Purpose of {kind} Certificate", f.get("purpose", ""), True, "select", purposes)]})
        sections.append({"step": 3, "title": "Birth Details", "fields": [
            fld("dob", "Date of Birth", p["dob"]),
            fld("birth_place", "Place of Birth", f.get("birth_place", ""), True, "select", ["Manipur", "Other"])]})
    step3 = "Income Details" if inc else ("Domicile Details" if svc == "DOM" else "PRC Details")
    uploaded = {d.doc_type: d for d in AssistDocument.query.filter_by(application_no=app.application_no)}
    docs = []
    for d in required_docs(app.service_code, p["age"]) + catalog.OPTIONAL_DOCS[app.service_code]:
        up = uploaded.get(d)
        docs.append({"type": d, "label": catalog.DOC_LABELS[d], "required": d in catalog.REQUIRED_DOCS[app.service_code],
                     "on_record": d in p["docs_on_record"], "uploaded": up.file_name if up else None,
                     "view": f"/assist/docs/{up.token}" if up else None,
                     "flag": d in (app.returned_docs or []),
                     "can_upload": editable and (app.status == "draft" or d in (app.returned_docs or []))})
    service = catalog.ALL_SERVICES[app.service_code]["title"]
    return {"application_no": app.application_no, "service": service, "status": app.status,
            "status_label": STATUS_LABELS[app.status], "editable": editable, "office": app.office,
            "remark": app.officer_remark if app.status == "returned" else None,
            "steps": ["Personal Details", "Address Details", step3, "Attachment Details"],
            "sections": sections,
            "documents": docs,
            "declaration": ("I hereby declare that the information given above and in the enclosed documents is true "
                            "to the best of my knowledge and belief and nothing has been concealed therein.")}


def save_upload(app: AssistApplication, doc_type: str, storage) -> AssistDocument:
    AssistDocument.query.filter_by(application_no=app.application_no, doc_type=doc_type).delete()
    doc = AssistDocument(application_no=app.application_no, doc_type=doc_type,
                         file_name=storage.filename or f"{doc_type}.pdf", mimetype=storage.mimetype,
                         data=storage.read(), token=secrets.token_urlsafe(16))
    db.session.add(doc)
    db.session.commit()
    return doc


def submit(app: AssistApplication, values: dict, declared: bool) -> tuple[bool, str]:
    """Validate and submit (or resubmit). Returns (ok, message for the form)."""
    if app.status not in ("draft", "returned"):
        return False, "This application has already been submitted."
    view = form_view(app)
    form = dict(app.form or {})
    for sec in view["sections"]:
        for fdef in sec["fields"]:
            if fdef["editable"]:
                v = str(values.get(fdef["key"]) or "").strip()
                if not v:
                    return False, f"Please fill in: {fdef['label']}."
                if fdef["type"] == "number" and not v.replace(",", "").isdigit():
                    return False, f"{fdef['label']} must be a number."
                form[fdef["key"]] = v.replace(",", "") if fdef["type"] == "number" else v
    missing = [d["label"] for d in view["documents"] if d["required"] and not (d["uploaded"] or d["on_record"])]
    if app.status == "returned":
        missing += [d["label"] for d in view["documents"] if d["flag"] and not d["uploaded"]]
    if missing:
        return False, "Please upload: " + "; ".join(dict.fromkeys(missing)) + "."
    if not declared:
        return False, "Please accept the declaration."

    es = EsCitizen.query.filter_by(manipur_citizen_id=app.citizen_id).first()
    resubmission = app.status == "returned"
    app.form, app.status, app.submissions = form, "under_review", (app.submissions or 0) + 1
    app.submitted_at, app.returned_docs, app.returned_fields = datetime.utcnow(), [], []
    _write_eseba_submission(app, es)
    app.ack_token = app.ack_token or secrets.token_urlsafe(16)
    app.ack_pdf = acknowledgement_pdf(app, es)
    db.session.add(AssistEvent(application_no=app.application_no, event="resubmitted" if resubmission else "submitted",
                               actor="citizen", note="Submitted on WhatsApp"))
    db.session.commit()
    return True, "resubmitted" if resubmission else "submitted"


def _write_eseba_submission(app: AssistApplication, es: EsCitizen):
    """Record the application and the uploaded documents in the e-Seba tables."""
    if not app.es_app_submission_id:
        sub = EsApplicationSubmission(citizen_id=es.citizen_id, application_no=app.application_no,
                                      mobile_number=es.mobile_number, full_name=es.full_name,
                                      father_name=es.father_name, gender=es.gender, date_of_birth=es.date_of_birth,
                                      salutation="Mr." if es.gender == "Male" else "Ms.",
                                      relationship_with_applicant="Self", type="whatsapp", submitted_by="Self")
        db.session.add(sub)
        db.session.flush()
        app.es_app_submission_id = sub.app_submission_id
    for d in AssistDocument.query.filter_by(application_no=app.application_no):
        if not EsAttachment.query.filter_by(app_submission_id=app.es_app_submission_id, document_type=d.doc_type,
                                            file_name=d.file_name).first():
            db.session.add(EsAttachment(app_submission_id=app.es_app_submission_id, document_type=d.doc_type,
                                        document_name=catalog.DOC_LABELS.get(d.doc_type), file_name=d.file_name))
        cd = CitizenDocument.query.filter_by(citizen_id=app.citizen_id, doc_type=d.doc_type).first()
        if cd:
            cd.status = "available"
    if app.service_code == "INC" and app.form.get("income"):
        db.session.add(EsIncomeDetail(citizen_id=es.citizen_id, app_submission_id=app.es_app_submission_id,
                                      occupation=app.form.get("occupation"), yearly_income=str(app.form["income"])))


# ---------------- officer actions ----------------
def officer_return(app: AssistApplication, docs: list[str], fields: list[str], remark: str):
    app.status, app.returned_docs, app.returned_fields = "returned", docs, fields
    app.officer_remark = remark
    db.session.add(AssistEvent(application_no=app.application_no, event="returned", actor="officer",
                               note=remark + (f" | Documents: {', '.join(docs)}" if docs else "")))
    db.session.commit()


def officer_reject(app: AssistApplication, reason: str):
    app.status, app.officer_remark, app.decided_at = "rejected", reason, datetime.utcnow()
    db.session.add(AssistEvent(application_no=app.application_no, event="rejected", actor="officer", note=reason))
    db.session.commit()


def officer_approve(app: AssistApplication, remark: str = ""):
    es = EsCitizen.query.filter_by(manipur_citizen_id=app.citizen_id).first()
    p = profile(es)
    male = es.gender == "Male"
    today = date.today()
    fy_end = cert_draw._financial_year_end(today)
    prefix = {"DOM": "DOM", "PRC": "PRC", "INC": "INC"}[app.service_code]
    count = AssistApplication.query.filter(AssistApplication.certificate_no.isnot(None)).count() + 1
    cert_no = f"{prefix}/MN/{today:%Y}/W{count:05d}"
    income = int(app.form.get("income") or 0)
    data = {"title": "Mr." if male else "Ms.", "relation": "S/O" if male else "D/O", "pronoun": "He" if male else "She",
            "name": es.full_name.upper(), "father": (es.father_name or "-").upper(), "house_no": p["house_no"] or "-",
            "locality": p["locality"].upper(), "po": p["po"].upper(), "ps": p["ps"].upper(),
            "subdivision": p["subdivision"] or "Lamphel", "district": p["district"] or "Imphal West",
            "occupation": app.form.get("occupation") or p["occupation"] or "-", "income": income,
            "application_no": app.application_no, "issue_date": today, "fy_end": fy_end}
    app.cert_token = secrets.token_urlsafe(16)
    buf = io.BytesIO()
    base = current_app.config["PUBLIC_BASE_URL"]
    cert_draw.draw_certificate(buf, app.service_code, data, f"{base}/assist/verify/{app.cert_token}")
    app.cert_pdf, app.certificate_no = buf.getvalue(), cert_no
    app.status, app.decided_at, app.officer_remark = "issued", datetime.utcnow(), remark or None
    valid_till = date(fy_end + 1, 3, 31) if app.service_code == "INC" else None
    cert_name = {"DOM": "Domicile Certificate", "PRC": "Permanent Resident Certificate",
                 "INC": "Income Certificate"}[app.service_code]
    db.session.add(EsCertificateIssued(citizen_id=es.citizen_id, app_submission_id=app.es_app_submission_id,
                                       application_no=app.application_no, cert_name=cert_name, cert_slno=cert_no,
                                       issued_by_office_id=p["subdivision_id"], cert_issueplace=app.office,
                                       issue_date=today, expiry_date=valid_till, status="Issued",
                                       username=es.full_name,
                                       applicant_occupation=data["occupation"] if app.service_code == "INC" else None,
                                       yearly_income=str(income) if app.service_code == "INC" else None,
                                       amount_words=cert_draw.amount_in_words(income) if app.service_code == "INC" else None,
                                       financial_year=f"{fy_end - 1}-{fy_end}", issued_by="Designated Officer (Demo)",
                                       issuer_designation="SDO"))
    # The proactive rule engine then sees the certificate as held
    db.session.add(ExistingCertificate(citizen_id=app.citizen_id, service_code="PRC" if app.service_code != "INC"
                                       else "INC", certificate_no=cert_no, issued_at=today, valid_till=valid_till))
    db.session.add(AssistEvent(application_no=app.application_no, event="approved", actor="officer",
                               note=f"Certificate {cert_no} issued"))
    db.session.commit()
    return cert_no


# ---------------- acknowledgement receipt ----------------
def acknowledgement_pdf(app: AssistApplication, es: EsCitizen) -> bytes:
    p = profile(es)
    buf = io.BytesIO()
    w, h = A4
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.setTitle("Acknowledgement Receipt - SPECIMEN")
    pdf.saveState()
    pdf.setFont("Helvetica-Bold", 54)
    pdf.setFillColor(colors.Color(0.9, 0.9, 0.9))
    pdf.translate(w / 2, h / 2)
    pdf.rotate(32)
    pdf.drawCentredString(0, 0, "SPECIMEN - PoC")
    pdf.restoreState()
    pdf.rect(8 * mm, 8 * mm, w - 16 * mm, h - 16 * mm)
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawCentredString(w / 2, h - 30 * mm, "GOVERNMENT OF MANIPUR")
    pdf.setFont("Helvetica", 10.5)
    pdf.drawCentredString(w / 2, h - 36 * mm, "e-Seba Manipur – Citizen Services")
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawCentredString(w / 2, h - 48 * mm, "ACKNOWLEDGEMENT RECEIPT")
    rows = [("Application No.", app.application_no),
            ("Service", catalog.ALL_SERVICES[app.service_code]["title"]),
            ("Applicant name", es.full_name), ("Father's / Mother's name", es.father_name or "-"),
            ("Mobile number", "******" + es.mobile_number[-4:]),
            ("Address", f"House No. {p['house_no']}, {p['locality']}, {p['subdivision']}, {p['district']}"),
            ("Purpose", (app.form or {}).get("purpose", "-")),
            ("Submitted through", "WhatsApp (e-Seba Manipur)"),
            ("Submitted on", (app.submitted_at or datetime.utcnow()).strftime("%d-%m-%Y %H:%M") + " UTC"),
            ("Processing office", app.office), ("Status", STATUS_LABELS[app.status])]
    y = h - 66 * mm
    for k, v in rows:
        pdf.setFont("Helvetica", 10.5)
        pdf.drawString(22 * mm, y, k)
        pdf.setFont("Helvetica-Bold", 10.5)
        pdf.drawString(75 * mm, y, str(v)[:80])
        pdf.setStrokeColor(colors.HexColor("#D5DBE1"))
        pdf.line(20 * mm, y - 3 * mm, w - 20 * mm, y - 3 * mm)
        y -= 9 * mm
    pdf.setFont("Helvetica-Bold", 10.5)
    pdf.drawString(22 * mm, y - 4 * mm, "Documents submitted")
    pdf.setFont("Helvetica", 10)
    view = form_view(app)
    y -= 11 * mm
    for d in view["documents"]:
        state = "uploaded on WhatsApp" if d["uploaded"] else ("on e-Seba record" if d["on_record"] else "not submitted")
        pdf.drawString(26 * mm, y, f"• {d['label']} – {state}")
        y -= 6 * mm
    pdf.setFont("Helvetica", 9.5)
    pdf.drawString(22 * mm, y - 6 * mm, "Keep this application number for future reference. You can track the status by "
                                        "replying STATUS on WhatsApp.")
    pdf.setFont("Helvetica", 7.5)
    pdf.drawCentredString(w / 2, 13 * mm, "Specimen generated from synthetic data by the e-Seba proof of concept. "
                                          "Not a valid receipt.")
    pdf.showPage()
    pdf.save()
    return buf.getvalue()
