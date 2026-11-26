"""Data ingestion (layer 2): reads the e-Seba source tables (es_*) and the Golden Record
(gr_residence), and builds the citizen view the rule engine works on.

  es_household            -> families
  es_citizen              -> citizens (name, date of birth, gender, relationship, occupation)
  gr_residence            -> citizens.residence_since
  es_income_detail        -> citizens.annual_income
  es_citizen.username     -> eseba_registrations (registered on the portal or not)
  es_attachment           -> citizen_documents (available / missing)
  es_certificate_issued   -> existing_certificates (valid / expired)

The write-back helpers keep the source tables current when the portal raises an event
(registration, document upload) or a certificate is issued.
"""
from datetime import datetime

from ..eseba_models import (EsApplicationSubmission, EsAttachment, EsCertificateIssued, EsCitizen,
                            EsDistrict, EsHousehold, EsIncomeDetail, EsSubdivision, GrResidence)
from ..extensions import db
from ..models import (Citizen, CitizenDocument, EsebaRegistration, ExistingCertificate, Family, IngestionRun)

DOC_TYPES = ["photo", "voter_id", "id_proof", "jamabandi_patta", "income_proof"]
CERT_SERVICE = {"Income Certificate": "INC", "Permanent Resident Certificate": "PRC",
                "Domicile Certificate": "PRC"}
SERVICE_CERT = {"INC": "Income Certificate", "PRC": "Permanent Resident Certificate"}


def sync(demo_numbers: dict[str, str] | None = None) -> dict:
    """Rebuild the working tables from the source tables. demo_numbers: DEMO id -> WhatsApp number."""
    demo_numbers = demo_numbers or {}
    started = datetime.utcnow()
    for model in (CitizenDocument, ExistingCertificate, EsebaRegistration, Citizen, Family):
        model.query.delete()
    db.session.flush()

    districts = {d.district_id: d.district_name for d in EsDistrict.query}
    citizens = EsCitizen.query.filter(EsCitizen.is_active.isnot(False), EsCitizen.deceased.isnot(True)).all()
    mci = {c.citizen_id: c.manipur_citizen_id for c in citizens}
    residence = {r.citizen_id: r.residing_date for r in GrResidence.query}
    income = {}
    for i in EsIncomeDetail.query.order_by(EsIncomeDetail.income_id):
        income[i.citizen_id] = i
    by_household = {}
    for c in citizens:
        by_household.setdefault(c.household_id, []).append(c)

    families = []
    for h in EsHousehold.query:
        members = by_household.get(h.household_id, [])
        head = next((m for m in members if m.other_field1 == "head"), members[0] if members else None)
        district = districts.get(head.permanent_district_id) if head else None
        families.append(Family(family_id=h.household_code, head_citizen_id=mci.get(head.citizen_id) if head else None,
                               address=f"House No. {h.house_no}, {h.address_line}", district=district))
    db.session.add_all(families)
    db.session.flush()
    hh_code = {h.household_id: h.household_code for h in EsHousehold.query}

    people, regs = [], []
    for c in citizens:
        inc = income.get(c.citizen_id)
        since = residence.get(c.citizen_id)
        people.append(Citizen(citizen_id=c.manipur_citizen_id, family_id=hh_code.get(c.household_id),
                              name=c.full_name, dob=c.date_of_birth, gender="M" if c.gender == "Male" else "F",
                              relation=c.other_field1, whatsapp_no=demo_numbers.get(c.manipur_citizen_id),
                              residence_since=since.year if since else None,
                              annual_income=int(inc.yearly_income) if inc and inc.yearly_income else 0,
                              occupation=inc.occupation if inc else ("Student" if c.other_field1 in ("son", "daughter")
                                                                     else None)))
        if c.username:
            regs.append(EsebaRegistration(citizen_id=c.manipur_citizen_id, eseba_user_id=c.username))
    db.session.add_all(people)
    db.session.flush()
    db.session.add_all(regs)

    # Documents: whatever is attached to any of the citizen's submissions counts as available
    owner = {a.app_submission_id: a.citizen_id for a in EsApplicationSubmission.query}
    held = {}
    for a in EsAttachment.query.filter(EsAttachment.is_active.isnot(False)):
        cid = owner.get(a.app_submission_id)
        if cid:
            held.setdefault(cid, set()).add(a.document_type)
    docs = [CitizenDocument(citizen_id=c.manipur_citizen_id, doc_type=d,
                            status="available" if d in held.get(c.citizen_id, set()) else "missing")
            for c in citizens for d in DOC_TYPES]
    db.session.add_all(docs)

    certs = []
    for ci in EsCertificateIssued.query:
        svc = CERT_SERVICE.get(ci.cert_name)
        if svc and ci.citizen_id in mci:
            certs.append(ExistingCertificate(citizen_id=mci[ci.citizen_id], service_code=svc,
                                             certificate_no=ci.cert_slno, issued_at=ci.issue_date,
                                             valid_till=ci.expiry_date))
    db.session.add_all(certs)

    finished = datetime.utcnow()
    stats = {"es_household": (len(families), len(families)), "es_citizen": (len(citizens), len(people)),
             "gr_residence": (len(residence), sum(1 for p in people if p.residence_since)),
             "es_income_detail": (len(income), len(income)), "es_attachment": (sum(map(len, held.values())), len(docs)),
             "es_certificate_issued": (EsCertificateIssued.query.count(), len(certs))}
    for source, (read, loaded) in stats.items():
        db.session.add(IngestionRun(source_id=source, rows_read=read, rows_loaded=loaded,
                                    rows_rejected=0, started_at=started, finished_at=finished))
    db.session.commit()
    return {"citizens": len(people), "families": len(families), "registered": len(regs),
            "documents": len(docs), "certificates": len(certs)}


# ---------------- write-back from portal events ----------------
def _es_citizen(manipur_id: str) -> EsCitizen | None:
    return EsCitizen.query.filter_by(manipur_citizen_id=manipur_id).first()


def mark_registered(manipur_id: str) -> None:
    c = _es_citizen(manipur_id)
    if c and not c.username:
        c.username, c.password_hash, c.type = f"user{c.citizen_id}", "pbkdf2:demo", "portal_user"
        db.session.commit()


def add_documents(manipur_id: str, doc_types: list[str]) -> None:
    c = _es_citizen(manipur_id)
    if not c:
        return
    sub = (EsApplicationSubmission.query.filter_by(citizen_id=c.citizen_id, type="profile").first()
           or EsApplicationSubmission(citizen_id=c.citizen_id, mobile_number=c.mobile_number,
                                      full_name=c.full_name, type="profile", submitted_by="citizen"))
    db.session.add(sub)
    db.session.flush()
    for d in doc_types:
        db.session.add(EsAttachment(app_submission_id=sub.app_submission_id, document_type=d,
                                    file_name=f"{d}_{c.citizen_id}.pdf"))
    db.session.commit()


def record_certificate(manipur_id: str, service_code: str, application_no: str, cert_no: str,
                       issue_date, expiry_date, office_id=None, income=None, occupation=None,
                       amount_words=None, financial_year=None) -> None:
    c = _es_citizen(manipur_id)
    if not c:
        return
    sub = EsApplicationSubmission(citizen_id=c.citizen_id, mobile_number=c.mobile_number, full_name=c.full_name,
                                  father_name=c.father_name, gender=c.gender, date_of_birth=c.date_of_birth,
                                  application_no=application_no, type="proactive", submitted_by="whatsapp")
    db.session.add(sub)
    db.session.flush()
    db.session.add(EsCertificateIssued(citizen_id=c.citizen_id, app_submission_id=sub.app_submission_id,
                                       application_no=application_no, cert_name=SERVICE_CERT[service_code],
                                       cert_slno=cert_no, issued_by_office_id=office_id, issue_date=issue_date,
                                       expiry_date=expiry_date, status="Issued", username=c.full_name,
                                       applicant_occupation=occupation, yearly_income=str(income) if income else None,
                                       amount_words=amount_words, financial_year=financial_year,
                                       issued_by="Designated Officer (Demo)", issuer_designation="SDO"))
    db.session.commit()


def citizen_profile(manipur_id: str) -> dict:
    """Everything a certificate needs, read from the e-Seba tables."""
    c = _es_citizen(manipur_id)
    if not c:
        return {}
    sub = db.session.get(EsSubdivision, c.permanent_subdivision_id) if c.permanent_subdivision_id else None
    dist = db.session.get(EsDistrict, c.permanent_district_id) if c.permanent_district_id else None
    inc = EsIncomeDetail.query.filter_by(citizen_id=c.citizen_id).order_by(EsIncomeDetail.income_id.desc()).first()
    return {"es": c, "subdivision": sub.subdivision_name if sub else "", "subdivision_id": sub.subdivision_id if sub else None,
            "district": dist.district_name if dist else "", "occupation": inc.occupation if inc else "",
            "yearly_income": int(inc.yearly_income) if inc and inc.yearly_income else 0}
