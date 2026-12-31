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
from ..services import eseba_client as eseba_api
from ..services import ws_sync
from . import catalog
from .models import AssistApplication, AssistDocument, AssistEvent, EsebaApiLog

# Domicile & OBC use the Permanent Resident certificate layout with their own titles
cert_draw.TITLES.setdefault("DOM", "DOMICILE CERTIFICATE")
cert_draw.TITLES.setdefault("OBC", "OBC CERTIFICATE")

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


def _fetch_active_service_entry(service_code: str, citizen_id: str | None = None) -> dict | None:
    """Call e-Seba GET /api/Services/active and return the matching service dict, or None."""
    svc_id = eseba_api.SERVICE_ID_MAP.get(service_code)
    user, pw = _account_for_citizen(citizen_id)
    if not (svc_id and user and pw and current_app.config.get("ESEBA_API_ENABLED")):
        return None
    client = eseba_api.EsebaClient(timeout=min(current_app.config.get("ESEBA_API_TIMEOUT", 15), 8))
    login = client.login_password(user, pw)
    token = (login.get("data") or {}).get("token")
    if not token:
        return None
    res = client.get_active_services(token)
    grouped = res.get("data") or {}
    if not isinstance(grouped, dict):
        return None
    for items in grouped.values():
        if not isinstance(items, list):
            continue
        for item in items:
            item_sid = item.get("ServiceId") if "ServiceId" in item else item.get("serviceId")
            if item_sid == svc_id:
                return item
    return None


def check_can_apply(es: EsCitizen, service_code: str) -> str | None:
    """Follow e-Seba's source-of-truth rules from GET /api/Services/active.

    - Annual limit: max 10 Submitted applications per service per calendar year (IsExceed).
    - Reapplication: allowed when CanApply is true (even if an earlier application is Submitted).
    - Fallback when API is disabled/unreachable: enforce the same 10/year local cap without blocking
      additional submissions while another application is Submitted/under_review.
    """
    if current_app.config.get("ESEBA_API_ENABLED"):
        try:
            entry = _fetch_active_service_entry(service_code, citizen_id=es.manipur_citizen_id)
            if entry:
                is_exceed = entry.get("IsExceed") if "IsExceed" in entry else entry.get("isExceed")
                can_apply = entry.get("CanApply") if "CanApply" in entry else entry.get("canApply")
                app_no = entry.get("ApplicationNo") or entry.get("applicationNo") or ""
                if is_exceed:
                    return (f"The Revenue Department allows at most {catalog.MAX_PER_YEAR} applications per service "
                            f"in a calendar year, and this limit has been reached.")
                if can_apply is False:
                    ref = f" ({app_no})" if app_no else ""
                    return (f"You already have an issued certificate for this service{ref} and cannot reapply "
                            f"yet (11-month reapplication rule).")
                return None
        except Exception:
            current_app.logger.warning("Failed to check /api/Services/active; falling back to local limit",
                                       exc_info=True)

    codes = catalog.SAME_SERVICE.get(service_code, [service_code])
    year_start = datetime(date.today().year, 1, 1)
    used = AssistApplication.query.filter(
        AssistApplication.citizen_id == es.manipur_citizen_id, AssistApplication.service_code.in_(codes),
        AssistApplication.submitted_at >= year_start).count()
    if used >= catalog.MAX_PER_YEAR:
        return (f"The Revenue Department allows at most {catalog.MAX_PER_YEAR} applications per service in a "
                f"calendar year, and this limit has been reached.")
    return None


def new_draft(es: EsCitizen, wa_id: str, service_code: str) -> AssistApplication:
    # Re-use an unfinished local draft for the same service
    draft = AssistApplication.query.filter_by(citizen_id=es.manipur_citizen_id, service_code=service_code,
                                              status="draft").first()
    active_entry = None
    if current_app.config.get("ESEBA_API_ENABLED"):
        try:
            active_entry = _fetch_active_service_entry(service_code, citizen_id=es.manipur_citizen_id)
        except Exception:
            current_app.logger.warning("Failed to fetch active service entry for draft resume", exc_info=True)

    remote_asid = None
    remote_no = None
    remote_step = None
    remote_remarks = None
    remote_status = None
    if active_entry:
        remote_asid = active_entry.get("asid")
        remote_no = active_entry.get("ApplicationNo") or active_entry.get("applicationNo")
        remote_step = active_entry.get("ApplicationStep") if "ApplicationStep" in active_entry else active_entry.get("applicationStep")
        remote_remarks = active_entry.get("Remarks") or active_entry.get("remarks")
        remote_status = active_entry.get("ApplicationStatus") or active_entry.get("applicationStatus")

    if draft:
        if remote_asid:
            f = dict(draft.form or {})
            f["eseba_asid"] = remote_asid
            if remote_no:
                f["eseba_application_no"] = remote_no
            if remote_step is not None:
                f["eseba_step"] = str(remote_step)
            if remote_remarks:
                f["eseba_remarks"] = remote_remarks
                draft.officer_remark = remote_remarks
            if remote_status:
                f["eseba_status"] = remote_status
            draft.form = f
            db.session.commit()
        return draft

    p = profile(es)
    form = {"purpose": "", "serial_no": "", "income": p["income"] or "", "occupation": p["occupation"],
            "birth_place": "Manipur"}
    if remote_asid:
        form["eseba_asid"] = remote_asid
        if remote_no:
            form["eseba_application_no"] = remote_no
        if remote_step is not None:
            form["eseba_step"] = str(remote_step)
        if remote_remarks:
            form["eseba_remarks"] = remote_remarks
        if remote_status:
            form["eseba_status"] = remote_status
    app = AssistApplication(application_no=_next_number(service_code), citizen_id=es.manipur_citizen_id,
                            wa_id=wa_id, service_code=service_code, status="draft", form=form,
                            officer_remark=remote_remarks or None,
                            office=f"SDO {p['subdivision']}" if p["subdivision"] else "SDO")
    db.session.add(app)
    note = f"Resumed e-Seba draft asid={remote_asid} step={remote_step}" if remote_asid else None
    db.session.add(AssistEvent(application_no=app.application_no, event="draft_created", actor="citizen", note=note))
    db.session.commit()
    ws_sync.sync_draft(app, draft_status="IN_PROGRESS")
    return app


def required_docs(service_code: str, age) -> list[str]:
    return list(catalog.REQUIRED_DOCS[service_code])


_MASTER_CACHE: dict = {"base_url": None, "ts": 0.0, "data": None}
_MASTER_TTL_SECONDS = 600


def _live_master_options():
    """Fetch Districts, SubDivisions, Circles, and Offices live from e-Seba (cached 10 min)."""
    import time

    base_url = current_app.config.get("ESEBA_BASE_URL", "")
    now = time.time()
    if (
        _MASTER_CACHE["data"]
        and _MASTER_CACHE["base_url"] == base_url
        and (now - _MASTER_CACHE["ts"]) < _MASTER_TTL_SECONDS
    ):
        return _MASTER_CACHE["data"]

    client = eseba_api.EsebaClient(timeout=min(current_app.config.get("ESEBA_API_TIMEOUT", 15), 8))
    dists_raw = (client.get_districts().get("data") or [])
    offices_raw = (client.get_offices().get("data") or [])

    dists = sorted(
        [{"value": str(d["id"]), "label": d["name"]} for d in dists_raw if d.get("id") is not None],
        key=lambda x: x["label"],
    )
    offices = sorted(
        [{"value": str(o["id"]), "label": o["name"]} for o in offices_raw if o.get("id") is not None],
        key=lambda x: x["label"],
    )
    subs = []
    circles = []
    for d in dists_raw:
        did = d.get("id")
        if did is None:
            continue
        try:
            s_rows = client.get_subdivisions(did).get("data") or []
        except eseba_api.EsebaApiError:
            continue
        for s in s_rows:
            sid = s.get("id")
            if sid is None:
                continue
            subs.append({"value": str(sid), "label": s["name"], "district_id": str(did)})
            try:
                c_rows = client.get_circles(sid).get("data") or []
            except eseba_api.EsebaApiError:
                continue
            for c in c_rows:
                if c.get("id") is not None:
                    circles.append({"value": str(c["id"]), "label": c["name"], "subdivision_id": str(sid)})

    subs.sort(key=lambda x: x["label"])
    circles.sort(key=lambda x: x["label"])
    if dists and offices:
        result = (dists, subs, circles, offices)
        _MASTER_CACHE["base_url"] = base_url
        _MASTER_CACHE["ts"] = now
        _MASTER_CACHE["data"] = result
        return result
    return None


def _master_options():
    if current_app.config.get("ESEBA_API_ENABLED"):
        try:
            live = _live_master_options()
            if live:
                return live
        except Exception:
            current_app.logger.warning("Failed to fetch live e-Seba masters; falling back to local mock tables",
                                       exc_info=True)
    from ..mock_eseba.models import MockCircle, MockDistrict, MockOffice, MockSubDivision
    dists = [{"value": str(d.id), "label": d.name}
             for d in MockDistrict.query.filter_by(is_active=True).order_by(MockDistrict.name).all()]
    subs = [{"value": str(s.id), "label": s.name, "district_id": str(s.district_id)}
            for s in MockSubDivision.query.filter_by(is_active=True).order_by(MockSubDivision.name).all()]
    circles = [{"value": str(c.id), "label": c.name, "subdivision_id": str(c.subdivision_id)}
               for c in MockCircle.query.filter_by(is_active=True).order_by(MockCircle.name).all()]
    offices = [{"value": str(o.id), "label": o.name}
               for o in MockOffice.query.filter_by(is_active=True).order_by(MockOffice.name).all()]
    if not dists:
        dists = [{"value": str(d.district_id), "label": d.district_name} for d in EsDistrict.query.all()]
    if not subs:
        subs = [{"value": str(s.subdivision_id), "label": s.subdivision_name, "district_id": str(s.district_id)}
                for s in EsSubdivision.query.all()]
    if not circles:
        circles = [{"value": "31", "label": "Senapati", "subdivision_id": "18"}]
    if not offices:
        offices = [{"value": "30", "label": "SDO Senapati"}]
    return dists, subs, circles, offices


def _to_bool(val, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "yes", "1", "on")


def _is_visible(fdef: dict, values: dict) -> bool:
    dep = fdef.get("depends_on")
    if not dep:
        return True
    cur = values.get(dep["field"], "")
    if "values" in dep:
        return str(cur).strip() in [str(x) for x in dep["values"]]
    if isinstance(dep.get("value"), bool):
        return _to_bool(cur) is dep["value"]
    return str(cur).strip() == str(dep["value"])


_PRELOAD_CACHE: dict = {}
_PRELOAD_TTL_SECONDS = 300


_DEMO_SLOT_IDS = ("DEMO1", "DEMO2", "DEMO3", "DEMO4", "DEMO5")


def _account_for_citizen(citizen_id: str | None = None) -> tuple[str | None, str | None]:
    """Return (username, password) for a given /assist citizen slot (DEMO1 -> account 0, DEMO2 -> account 1, etc.)."""
    accounts = current_app.config.get("ESEBA_TEST_USERS_PARSED")
    if accounts is None:
        from ..config import Config
        accounts = Config.eseba_test_accounts()
    if not accounts:
        return None, None
    idx = 0
    if citizen_id in _DEMO_SLOT_IDS:
        slot = _DEMO_SLOT_IDS.index(citizen_id)
        idx = slot if slot < len(accounts) else 0
    return accounts[idx]


def _live_preload(service_code: str, citizen_id: str | None = None, asid: int | None = None) -> dict | None:
    """Fetch citizen preload details from staging for the selected account (cached 5 min)."""
    import time

    svc_id = eseba_api.SERVICE_ID_MAP.get(service_code)
    user, pw = _account_for_citizen(citizen_id)
    base_url = current_app.config.get("ESEBA_BASE_URL", "")
    if not (svc_id and user and pw and current_app.config.get("ESEBA_API_ENABLED")):
        return None
    cache_key = (base_url, user, svc_id, asid)
    now = time.time()
    if cache_key in _PRELOAD_CACHE and (now - _PRELOAD_CACHE[cache_key]["ts"]) < _PRELOAD_TTL_SECONDS:
        return _PRELOAD_CACHE[cache_key]["data"]
    client = eseba_api.EsebaClient(timeout=min(current_app.config.get("ESEBA_API_TIMEOUT", 15), 8))
    login = client.login_password(user, pw)
    token = (login.get("data") or {}).get("token")
    if not token:
        return None
    res = client.preload(svc_id, token, asid=asid)
    data = res.get("data") or {}
    if data:
        _PRELOAD_CACHE[cache_key] = {"ts": now, "data": data}
        return data
    return None


def form_view(app: AssistApplication) -> dict:
    """Everything the form card shows; aligns Steps 1-4 with e-Seba /api/ui/schema/{2,3}."""
    es = EsCitizen.query.filter_by(manipur_citizen_id=app.citizen_id).first()
    p = profile(es)
    live_pd = {}
    live_addr = {}
    live_add = {}
    if current_app.config.get("ESEBA_API_ENABLED"):
        try:
            pl = _live_preload(app.service_code, citizen_id=app.citizen_id, asid=(app.form or {}).get("eseba_asid"))
            if pl:
                live_pd = pl.get("personalDetail") or {}
                live_addr = pl.get("revenueAddress") or {}
                live_add = pl.get("additionalDetails") or {}
                if live_pd.get("applicantName"):
                    p["name"] = live_pd["applicantName"]
                if live_pd.get("gender"):
                    p["gender"] = live_pd["gender"]
                if live_pd.get("mobileNo"):
                    p["mobile"] = str(live_pd["mobileNo"])
                if live_add.get("fatherName"):
                    p["father"] = live_add["fatherName"]
                elif not live_pd.get("relationshipName"):
                    # Avoid leaking local demo seed father name when staging preload returns null
                    p["father"] = ""
                if live_add.get("motherName"):
                    p["mother"] = live_add["motherName"]
                if live_add.get("religion"):
                    p["religion"] = live_add["religion"]
                if live_add.get("dateOfBirth"):
                    raw_dob = str(live_add["dateOfBirth"]).strip()[:10]
                    parts = raw_dob.split("-")
                    if len(parts) == 3 and len(parts[0]) == 2 and len(parts[2]) == 4:
                        p["dob"] = f"{parts[2]}-{parts[1]}-{parts[0]}"
                    else:
                        p["dob"] = raw_dob
                if live_addr.get("presentDistrictId") is not None:
                    p["district_id"] = str(live_addr["presentDistrictId"])
                if live_addr.get("presentSubdivisionId") is not None:
                    p["subdivision_id"] = str(live_addr["presentSubdivisionId"])
                if live_addr.get("presentLocality"):
                    p["locality"] = live_addr["presentLocality"]
                if live_addr.get("presentHouseNo"):
                    p["house_no"] = live_addr["presentHouseNo"]
                if live_addr.get("presentPincode"):
                    p["pincode"] = str(live_addr["presentPincode"])
                if live_addr.get("presentPo"):
                    p["po"] = live_addr["presentPo"]
                if live_addr.get("presentPs"):
                    p["ps"] = live_addr["presentPs"]
        except Exception:
            current_app.logger.warning("Failed to fetch live e-Seba preload; falling back to local profile",
                                       exc_info=True)
    f = app.form or {}
    editable = app.status in ("draft", "returned")
    returned_fields = app.returned_fields or []
    dists, subs, circles, offices = _master_options()
    fld = lambda key, label, value, edit=False, kind="text", options=None, req=True, depends_on=None: {  # noqa: E731
        "key": key, "label": label, "value": value, "editable": editable and edit
        and (app.status == "draft" or key in returned_fields), "type": kind, "options": options or [], "input": edit,
        "required": req, "depends_on": depends_on, "flag": key in returned_fields}

    svc = app.service_code
    inc = svc == "INC"
    salutation = (f.get("salutation") or live_pd.get("salutation")
                  or ("Mr." if p["gender"] == "Male" else "Ms." if p["gender"] == "Female" else "None"))
    rel_opts = ["Father", "Mother", "Husband", "Son", "Daughter"] if inc else ["Father", "Mother", "Husband"]

    personal = [
        fld("salutation", "Salutation", salutation, True, "select",
            ["Mr.", "Mrs.", "Shri.", "Smt.", "Dr.", "Miss.", "Km.", "None"]),
        fld("name", "Applicant Name (Income Holder Name)" if inc else "Applicant Name", f.get("name") or p["name"], True),
        fld("relationshipWithApplicant", "Relationship with Applicant",
            f.get("relationshipWithApplicant") or live_pd.get("relationshipWithApplicant") or "Father", True, "select", rel_opts),
        fld("relationshipName", "Father's / Mother's / Husband's Name",
            f.get("relationshipName") or live_pd.get("relationshipName") or p["father"], True),
        fld("gender", "Gender", f.get("gender") or p["gender"], True, "select", ["Male", "Female", "Transgender", "Other"]),
        fld("mobile", "Mobile No", "******" + p["mobile"][-4:]),
        fld("submittedBy", "Application Submitted by",
            f.get("submittedBy") or live_pd.get("submittedBy") or "Self", True, "select",
            ["Brother", "Sister", "Father", "Mother", "Husband", "Self"]),
        fld("email", "Email ID", f.get("email") or live_pd.get("email") or f"{app.citizen_id.lower()}@example.com", True),
        fld("issuingAuthority", "Specify Issuing Authority",
            f.get("issuingAuthority") or live_pd.get("issuingAuthority") or "", True, req=False),
    ]

    address = [
        fld("presentDistrictId", "District", str(f.get("presentDistrictId") or p["district_id"] or "5"), True, "select", dists),
        fld("presentSubdivisionId", "Sub Division", str(f.get("presentSubdivisionId") or p["subdivision_id"] or "18"), True, "select", subs),
        fld("presentCircle", "Circle", str(f.get("presentCircle") or live_addr.get("presentCircle") or "31"), True, "select", circles),
        fld("presentLocality", "Address / Locality", f.get("presentLocality") or p["locality"], True),
        fld("presentHouseNo", "House / Door No", f.get("presentHouseNo") or p["house_no"], True, req=False),
        fld("presentPincode", "Pin Code", f.get("presentPincode") or p["pincode"], True, "number"),
        fld("presentPo", "Post Office", f.get("presentPo") or p["po"], True),
        fld("presentPs", "Police Station", f.get("presentPs") or p["ps"], True),
    ]

    sections = [{"step": 1, "title": "Personal Details", "fields": personal},
                {"step": 2, "title": "Address Details", "fields": address}]
    if inc:
        sections.append({"step": 3, "title": "Occupation Details", "fields": [
            fld("purpose", "Reason for Income Certificate", f.get("purpose", ""), True),
            fld("occupation", "Occupation of Applicant", f.get("occupation", ""), True, req=False),
            fld("income", "Yearly Income from Occupation (Digits Only)", f.get("income", ""), True, "number"),
            fld("otherIncome", "Is any Income from other sources?", f.get("otherIncome", "No"), True, "select", ["No", "Yes"]),
            fld("otherIncomeDetail", "Other Source of Yearly Income", f.get("otherIncomeDetail", ""), True, req=True,
                depends_on={"field": "otherIncome", "value": "Yes"}),
            fld("otherIncomeSource", "Yearly Income (Digits Only)", f.get("otherIncomeSource", ""), True, "number", req=True,
                depends_on={"field": "otherIncome", "value": "Yes"})]})
        sections.append({"step": 3, "title": "Employer Details", "fields": [
            fld("employerName", "Employer Name", f.get("employerName", ""), True, req=False),
            fld("employerAddress", "Employer Address", f.get("employerAddress", ""), True, req=False),
            fld("employerMobileNo", "Employer Mobile No", f.get("employerMobileNo", ""), True, "number", req=False)]})
    else:
        kind = "Domicile" if svc == "DOM" else "Permanent Resident"
        if svc == "DOM":
            sections.append({"step": 3, "title": "Domicile Details", "fields": [
                fld("epic", "EPIC No. (if issued)", f.get("epic") or p["epic"], True, req=False),
                fld("serial_no", "Serial Number in Electoral Roll", f.get("serial_no", ""), True, "number", req=False),
                fld("issuedBefore", "Is Domicile earlier issued to Applicant?", _to_bool(f.get("issuedBefore"), False), True, "checkbox", req=False),
                fld("purpose", "Purpose of Domicile Certificate", f.get("purpose", ""), True),
                fld("domicileType", "Type of Domicile Certificate by", f.get("domicileType", "Birth"), True, "select", ["Birth", "Residence"])]})
            sections.append({"step": 3, "title": "Birth Details", "fields": [
                fld("dob", "Date of Birth", p["dob"]),
                fld("birth_place", "Place of Birth", f.get("birth_place", "Manipur"), True, "select", ["Manipur", "Other"]),
                fld("districtId", "District", str(f.get("districtId") or p["district_id"] or "5"), True, "select", dists, req=True,
                    depends_on={"field": "birth_place", "value": "Manipur"}),
                fld("otherPlace", "Other Place of Birth", f.get("otherPlace", ""), True, req=False,
                    depends_on={"field": "birth_place", "value": "Other"})]})
            sections.append({"step": 3, "title": "Residence Details", "fields": [
                fld("residingDate", "Residing Since", f.get("residingDate") or "2010-01-01", True, "date"),
                fld("stayingDuration", "Total Period of Stay in years", f.get("stayingDuration") or "10", True, "number"),
                fld("ownerOfProperty", "Ownership of Immovable Property in Manipur", _to_bool(f.get("ownerOfProperty"), False), True, "checkbox", req=False),
                fld("propertyDetail", "Property Details and others proof/details including Symbol", f.get("propertyDetail", ""), True, req=True,
                    depends_on={"field": "ownerOfProperty", "value": True}),
                fld("residingDuration", "Continuous Residence in Manipur for the last 10 years", _to_bool(f.get("residingDuration"), True), True, "checkbox", req=False)]})
            sections.append({"step": 3, "title": "Education Details", "fields": [
                fld("education", "Are you Educated?", _to_bool(f.get("education"), False), True, "checkbox", req=False),
                fld("examName", "Name of Examination", f.get("examName", ""), True,
                    depends_on={"field": "education", "value": True}),
                fld("boardUniversity", "Name", f.get("boardUniversity", ""), True,
                    depends_on={"field": "education", "value": True}),
                fld("certificateNo", "Certificate No.", f.get("certificateNo", ""), True,
                    depends_on={"field": "education", "value": True}),
                fld("subjectName", "Subjects", f.get("subjectName", ""), True,
                    depends_on={"field": "education", "value": True}),
                fld("yearOfPassing", "Year of Passing", f.get("yearOfPassing", ""), True, "number",
                    depends_on={"field": "education", "value": True})]})
        elif svc == "OBC":
            obc_religions = ["Christianity", "Hinduism", "Islam", "Jainism", "Sikhism", "Sanamahism", "Other"]
            obc_subcastes = [
                "Badi", "Damai", "Kami", "Meetei", "Meetei Sanamahi",
                "Meitei", "Meitei Brahmin", "Meitei Pangal", "Meitei Rajkumar",
                "Sarki", "Teli",
            ]
            obc_relations = ["Aunt", "Uncle", "Brother", "Sister", "Father", "Mother", "Husband", "Self", "Other"]
            sections.append({"step": 3, "title": "OBC Details", "fields": [
                fld("dob", "Date of Birth", f.get("dob") or p["dob"], True, "date"),
                fld("birth_place", "Place of Birth", f.get("birth_place", "Manipur"), True, "select", ["Manipur", "Other"]),
                fld("districtId", "District", str(f.get("districtId") or p["district_id"] or "5"), True, "select", dists, req=False,
                    depends_on={"field": "birth_place", "value": "Manipur"}),
                fld("otherPlace", "Other Place of Birth", f.get("otherPlace", ""), True, req=False,
                    depends_on={"field": "birth_place", "value": "Other"}),
                fld("purpose", "Purpose of OBC Certificate", f.get("purpose", ""), True),
                fld("fatherName", "Father Name", f.get("fatherName") or live_add.get("fatherName") or p.get("father") or "", True),
                fld("motherName", "Mother Name", f.get("motherName") or live_add.get("motherName") or p.get("mother") or "", True),
                fld("religion", "Religion", f.get("religion") or live_add.get("religion") or p.get("religion") or "Hinduism", True, "select", obc_religions),
                fld("caste", "Category", "OBC", True, "select", ["OBC"]),
                fld("subCaste", "Sub Caste", f.get("subCaste") or "", True, "select", obc_subcastes),
                fld("serialNo", "Serial No. of the Caste in the Central List of OBCs", f.get("serialNo", ""), True, req=False),
                fld("certificateIssuance", "Have you/any of your family member been issued OBC Certificate from Manipur?",
                    f.get("certificateIssuance", "No"), True, "select", ["No", "Yes"]),
                fld("certificateHolderName", "Name of Certificate Holder", f.get("certificateHolderName", ""), True, req=False,
                    depends_on={"field": "certificateIssuance", "value": "Yes"}),
                fld("relationWithApplicant", "Relation with Applicant", f.get("relationWithApplicant", ""), True, "select", obc_relations, req=False,
                    depends_on={"field": "certificateIssuance", "value": "Yes"}),
                fld("certificateNo", "Certificate No", f.get("certificateNo", ""), True, req=False,
                    depends_on={"field": "certificateIssuance", "value": "Yes"}),
                fld("obcIssuingAuthority", "Issuing Authority", f.get("obcIssuingAuthority", ""), True, req=False,
                    depends_on={"field": "certificateIssuance", "value": "Yes"}),
                fld("dateOfIssue", "Date of Issue", f.get("dateOfIssue", ""), True, "date", req=False,
                    depends_on={"field": "certificateIssuance", "value": "Yes"}),
            ]})
        else:
            # PRC (serviceId = 1) matching /api/ui/schema/1
            sections.append({"step": 3, "title": "Additional Details", "fields": [
                fld("epic", "EPIC No", f.get("epic") or p["epic"], True, req=True),
                fld("serial_no", "Serial Number in Electoral Roll", f.get("serial_no", ""), True, "number", req=False),
                fld("dob", "Date of Birth", f.get("dob") or p["dob"], True, "date"),
                fld("purpose", "Purpose", f.get("purpose", ""), True),
                fld("birth_place", "Place of Birth", f.get("birth_place", "Manipur"), True, "select", ["Manipur", "Other"]),
                fld("districtId", "District", str(f.get("districtId") or p["district_id"] or "5"), True, "select", dists, req=False,
                    depends_on={"field": "birth_place", "value": "Manipur"}),
                fld("otherPlace", "Other Place of Birth", f.get("otherPlace", ""), True, req=False,
                    depends_on={"field": "birth_place", "value": "Other"}),
                fld("residingDate", "The Year & the Date from which Applicant is residing",
                    f.get("residingDate") or "2010-01-01", True, "date"),
                fld("stayingDuration", "Total Period of Stay in years", f.get("stayingDuration") or "10", True, "number"),
            ]})
    step3 = {"INC": "Income Details", "DOM": "Domicile Details", "PRC": "PRC Details", "OBC": "OBC Details"}.get(svc, "Details")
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
            "office_id": str(f.get("officeId") or current_app.config.get("ESEBA_DEFAULT_OFFICE_ID", 30)),
            "offices": offices,
            "remark": app.officer_remark if app.status == "returned" else None,
            "steps": ["Personal Details", "Address Details", step3, "Attachment Details"],
            "sections": sections,
            "documents": docs,
            "declaration": ("I hereby declare that the information given above and in the enclosed documents is true "
                            "to the best of my knowledge and belief and nothing has been concealed therein.")}


def save_upload(app: AssistApplication, doc_type: str, storage) -> AssistDocument:
    AssistDocument.query.filter_by(application_no=app.application_no, doc_type=doc_type).delete()
    raw = storage.read()
    doc = AssistDocument(application_no=app.application_no, doc_type=doc_type,
                         file_name=storage.filename or f"{doc_type}.pdf", mimetype=storage.mimetype,
                         data=raw, token=secrets.token_urlsafe(16))
    db.session.add(doc)
    db.session.commit()
    ws_sync.sync_document(app, doc_type, doc.file_name, doc.mimetype, raw, storage_uri=f"/assist/docs/{doc.token}")
    return doc


def submit(app: AssistApplication, values: dict, declared: bool) -> tuple[bool, str]:
    """Validate and submit (or resubmit). Returns (ok, message for the form)."""
    if app.status not in ("draft", "returned"):
        return False, "This application has already been submitted."
    view = form_view(app)
    form = dict(app.form or {})
    if values.get("officeId"):
        form["officeId"] = str(values["officeId"]).strip()
    merged = {**form, **values}
    for sec in view["sections"]:
        for fdef in sec["fields"]:
            if fdef["editable"]:
                if not _is_visible(fdef, merged):
                    continue
                if fdef["type"] == "checkbox":
                    form[fdef["key"]] = _to_bool(values.get(fdef["key"]))
                    continue
                v = str(values.get(fdef["key"]) or "").strip()
                if not v:
                    if not fdef.get("required", True):
                        continue
                    return False, f"Please fill in: {fdef['label']}."
                if fdef["type"] == "number" and not v.replace(",", "").isdigit():
                    return False, f"{fdef['label']} must be a number."
                form[fdef["key"]] = v.replace(",", "") if fdef["type"] == "number" else v
    sal_gender = {"Mr.": "Male", "Shri.": "Male", "Mrs.": "Female", "Smt.": "Female", "Miss.": "Female", "Km.": "Female"}
    if form.get("salutation") in sal_gender:
        form["gender"] = sal_gender[form["salutation"]]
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
    db.session.commit()  # Release SQLite write lock before outbound HTTP call (safe on Postgres too)
    if current_app.config.get("ESEBA_API_ENABLED"):
        try:
            remote = submit_to_eseba_api(app, es, declared=declared)
            form = dict(app.form or {})
            form["eseba_asid"] = remote["asid"]
            form["eseba_application_no"] = remote["application_no"]
            form["eseba_office_name"] = remote.get("office_name") or app.office
            form["eseba_status"] = remote["status"]
            form["eseba_progress"] = remote["progress"]
            app.form = form
            app.es_app_submission_id = remote["asid"]
            db.session.add(AssistEvent(
                application_no=app.application_no,
                event="eseba_api_submitted",
                actor="system",
                note=f"e-Seba API ApplicationNo: {remote['application_no']} (asid={remote['asid']})",
            ))
        except eseba_api.EsebaApiError as exc:
            db.session.add(AssistEvent(
                application_no=app.application_no,
                event="eseba_api_error",
                actor="system",
                note=str(exc),
            ))
    app.ack_token = app.ack_token or secrets.token_urlsafe(16)
    app.ack_pdf = acknowledgement_pdf(app, es)
    db.session.add(AssistEvent(application_no=app.application_no, event="resubmitted" if resubmission else "submitted",
                               actor="citizen", note="Submitted on WhatsApp"))
    db.session.commit()
    ws_sync.sync_draft(app, draft_status="SUBMITTED")
    ws_sync.sync_consent(
        app.wa_id,
        purpose=f"APPLICATION_DECLARATION_{app.service_code}",
        status="GRANTED",
        version="v1",
        remarks=f"Declaration accepted on submission of {(app.form or {}).get('eseba_application_no') or app.application_no}",
    )
    ws_sync.sync_application_status(
        app,
        event_status="RESUBMITTED" if resubmission else "SUBMITTED",
        actor_type="CITIZEN",
        source="WHATSAPP",
        remarks="Submitted on WhatsApp",
    )
    return True, "resubmitted" if resubmission else "submitted"


def _log_api_call(app_no: str, service_code: str):
    def _writer(step, method, endpoint, http_status, ok, request_payload=None, response_payload=None):
        # Trim giant nested EF Core payloads from regis/attachment if huge, keeping summary keys
        safe_resp = response_payload
        if isinstance(response_payload, dict) and isinstance(response_payload.get("data"), dict):
            d = response_payload["data"]
            if "Citizen" in d or "Service" in d or "AppSubmission" in d:
                safe_resp = {
                    **response_payload,
                    "data": {k: v for k, v in d.items() if k not in ("Citizen", "Service", "SubmissionProcesses", "AppSubmission")},
                }
        db.session.add(EsebaApiLog(
            application_no=app_no,
            service_code=service_code,
            step=step,
            method=method,
            endpoint=endpoint,
            http_status=http_status,
            ok=ok,
            request_payload=request_payload if isinstance(request_payload, (dict, list)) else None,
            response_payload=safe_resp if isinstance(safe_resp, (dict, list)) else None,
        ))
        db.session.commit()  # Commit immediately to release SQLite write lock before next HTTP call
        ws_sync.sync_api_log(
            application_no=app_no,
            service_code=service_code,
            step=step,
            method=method,
            endpoint=endpoint,
            http_status=http_status,
            ok=ok,
            request_payload=request_payload if isinstance(request_payload, (dict, list)) else None,
            response_payload=safe_resp if isinstance(safe_resp, (dict, list)) else None,
        )
    return _writer


def submit_to_eseba_api(app: AssistApplication, es: EsCitizen, declared: bool = True,
                        token: str | None = None, client: eseba_api.EsebaClient | None = None) -> dict:
    """Push an /assist application to the configured e-Seba API (mock, staging, or live production)."""
    svc_id = eseba_api.SERVICE_ID_MAP.get(app.service_code)
    if not svc_id:
        raise eseba_api.EsebaApiError(f"Unsupported service code for e-Seba API: {app.service_code}")
    client = client or eseba_api.EsebaClient(on_log=_log_api_call(app.application_no, app.service_code))
    if client.on_log is None:
        client.on_log = _log_api_call(app.application_no, app.service_code)
    form = dict(app.form or {})
    phone = (es.mobile_number or "")[-10:]
    progress = []

    # Acquire JWT if caller did not pass one:
    #   1. If ESEBA_TEST_USERNAME & ESEBA_TEST_PASSWORD are set, use POST /api/Citizens/login (staging)
    #   2. Otherwise fall back to OTP flow (works automatically against local mock via X-Mock-Otp)
    if not token:
        test_user, test_pass = _account_for_citizen(app.citizen_id)
        if test_user and test_pass:
            login = client.login_password(test_user, test_pass)
            token = (login.get("data") or {}).get("token")
            if not token:
                raise eseba_api.EsebaApiError(f"Failed to obtain JWT token from login: {login.get('msg')}")
            progress.append({"step": "Login (JWT)", "ok": True})
        else:
            _, mock_otp = client.send_otp(phone)
            if not mock_otp:
                raise eseba_api.EsebaApiError("JWT token required for live e-Seba API submission.")
            login = client.verify_otp(phone, mock_otp)
            token = (login.get("data") or {}).get("token")
            if not token:
                raise eseba_api.EsebaApiError(f"Failed to obtain JWT token: {login.get('msg')}")

    # Step 1: Personal details (regis)
    reg_form = dict(form)
    try:
        pl = _live_preload(app.service_code, citizen_id=app.citizen_id)
        if pl:
            live_pd = pl.get("personalDetail") or {}
            if live_pd.get("mobileNo") and not reg_form.get("mobileNo"):
                reg_form["mobileNo"] = str(live_pd["mobileNo"])
            if live_pd.get("email") and not reg_form.get("email"):
                reg_form["email"] = live_pd["email"]
    except Exception:
        pass
    reg_payload = eseba_api.build_regis_payload(es, reg_form)
    reg_res = client.save_regis(svc_id, token, reg_payload, asid=form.get("eseba_asid"))
    asid = (reg_res.get("data") or {}).get("AppSubmissionId")
    if not asid:
        raise eseba_api.EsebaApiError(f"regis did not return AppSubmissionId: {reg_res}")
    progress.append({"step": "Personal Details", "ok": True})

    # Step 2: Address details
    circle_id = current_app.config.get("ESEBA_DEFAULT_CIRCLE_ID", 31)
    client.save_address(svc_id, token, asid, eseba_api.build_address_payload(es, form, default_circle_id=circle_id))
    progress.append({"step": "Address Details", "ok": True})

    # Step 3: Service-specific details
    if app.service_code == "DOM":
        client.save_domicile_details(svc_id, token, asid, eseba_api.build_domicile_payload(es, form))
        progress.append({"step": "Domicile Details", "ok": True})
    elif app.service_code == "INC":
        client.save_income_details(svc_id, token, asid, eseba_api.build_income_payload(form))
        progress.append({"step": "Income Details", "ok": True})
    elif app.service_code == "PRC":
        client.save_prc_details(svc_id, token, asid, eseba_api.build_prc_payload(es, form))
        progress.append({"step": "PRC Details", "ok": True})
    elif app.service_code == "OBC":
        client.save_caste_details(svc_id, token, asid, eseba_api.build_obc_payload(es, form))
        progress.append({"step": "OBC Details", "ok": True})

    # Step 4: Upload any attached documents
    uploaded_refs = {}
    uploaded_count = 0
    for d in AssistDocument.query.filter_by(application_no=app.application_no):
        api_doc_type = eseba_api.DOC_TYPE_MAP.get(d.doc_type, "otherDoc1")
        api_doc_name = eseba_api.DOC_NAME_MAP.get(api_doc_type, api_doc_type)
        up = client.upload_attachment(
            svc_id, token, asid, api_doc_type, api_doc_name, d.file_name, d.data, d.mimetype
        )
        if up.get("success") or up.get("status"):
            uploaded_data = up.get("data") or {}
            file_path = uploaded_data.get("FilePath") or uploaded_data.get("fileUrl") or uploaded_data.get("FileName") or uploaded_data.get("fileName", d.file_name)
            file_name = uploaded_data.get("FileName") or uploaded_data.get("fileName") or d.file_name
            uploaded_refs[api_doc_type] = file_path
            uploaded_refs[f"{api_doc_type}_name"] = file_name
            uploaded_count += 1
    progress.append({"step": f"Documents ({uploaded_count} uploaded)", "ok": True})

    # Step 5: Final submission
    office_id = int(form.get("officeId") or current_app.config.get("ESEBA_DEFAULT_OFFICE_ID", 30))
    sub_res = client.submit_revenue_application(
        svc_id, token, asid, eseba_api.build_submit_payload(office_id, declared, uploaded_refs)
    )
    sub_data = sub_res.get("data") or {}
    progress.append({"step": "Final Submission", "ok": True})
    return {
        "asid": asid,
        "application_no": sub_data.get("ApplicationNo") or app.application_no,
        "status": sub_data.get("Status") or "Submitted",
        "office_name": sub_data.get("OfficeName") or app.office,
        "date_of_submission": sub_data.get("DateOfSubmission") or "",
        "progress": progress,
        "response": sub_res,
    }


def check_remote_status(app: AssistApplication, client: eseba_api.EsebaClient | None = None) -> dict:
    """Query the real/mock e-Seba check-application endpoint for this application and log it."""
    remote_no = (app.form or {}).get("eseba_application_no") or app.application_no
    client = client or eseba_api.EsebaClient(on_log=_log_api_call(app.application_no, app.service_code))
    if client.on_log is None:
        client.on_log = _log_api_call(app.application_no, app.service_code)
    res = client.check_application(remote_no)
    db.session.commit()
    return res


def fetch_remote_pdf(app: AssistApplication, client: eseba_api.EsebaClient | None = None) -> dict:
    """Query the real/mock e-Seba Get-Pdf endpoint for this application."""
    remote_no = (app.form or {}).get("eseba_application_no") or app.application_no
    client = client or eseba_api.EsebaClient()
    return client.get_signed_pdf(remote_no)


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
    ws_sync.sync_application_status(
        app, event_status="RETURNED", actor_type="DEPARTMENT", source="OFFICER_PORTAL",
        remarks=remark, flagged_fields={"docs": docs, "fields": fields},
    )


def officer_reject(app: AssistApplication, reason: str):
    app.status, app.officer_remark, app.decided_at = "rejected", reason, datetime.utcnow()
    db.session.add(AssistEvent(application_no=app.application_no, event="rejected", actor="officer", note=reason))
    db.session.commit()
    ws_sync.sync_application_status(
        app, event_status="REJECTED", actor_type="DEPARTMENT", source="OFFICER_PORTAL", remarks=reason,
    )


def officer_approve(app: AssistApplication, remark: str = ""):
    es = EsCitizen.query.filter_by(manipur_citizen_id=app.citizen_id).first()
    p = profile(es)
    male = es.gender == "Male"
    today = date.today()
    fy_end = cert_draw._financial_year_end(today)
    prefix = {"DOM": "DOM", "PRC": "PRC", "INC": "INC", "OBC": "OBC"}[app.service_code]
    count = AssistApplication.query.filter(AssistApplication.certificate_no.isnot(None)).count() + 1
    cert_no = f"{prefix}/MN/{today:%Y}/W{count:05d}"
    income = int(app.form.get("income") or 0)
    form = app.form or {}
    shown_name = form.get("name") or es.full_name
    shown_father = form.get("relationshipName") or es.father_name or "-"
    data = {"title": "Mr." if male else "Ms.", "relation": "S/O" if male else "D/O", "pronoun": "He" if male else "She",
            "name": shown_name.upper(), "father": shown_father.upper(), "house_no": form.get("presentHouseNo") or p["house_no"] or "-",
            "locality": (form.get("presentLocality") or p["locality"]).upper(), "po": (form.get("presentPo") or p["po"]).upper(),
            "ps": (form.get("presentPs") or p["ps"]).upper(),
            "subdivision": p["subdivision"] or "Lamphel", "district": p["district"] or "Imphal West",
            "occupation": form.get("occupation") or p["occupation"] or "-", "income": income,
            "application_no": app.application_no, "issue_date": today, "fy_end": fy_end}
    app.cert_token = secrets.token_urlsafe(16)
    buf = io.BytesIO()
    base = current_app.config["PUBLIC_BASE_URL"]
    cert_draw.draw_certificate(buf, app.service_code, data, f"{base}/assist/verify/{app.cert_token}")
    app.cert_pdf, app.certificate_no = buf.getvalue(), cert_no
    app.status, app.decided_at, app.officer_remark = "issued", datetime.utcnow(), remark or None
    valid_till = date(fy_end + 1, 3, 31) if app.service_code == "INC" else None
    cert_name = {"DOM": "Domicile Certificate", "PRC": "Permanent Resident Certificate",
                 "INC": "Income Certificate", "OBC": "OBC Certificate"}[app.service_code]
    db.session.add(EsCertificateIssued(citizen_id=es.citizen_id, app_submission_id=app.es_app_submission_id,
                                       application_no=app.application_no, cert_name=cert_name, cert_slno=cert_no,
                                       issued_by_office_id=p["subdivision_id"], cert_issueplace=app.office,
                                       issue_date=today, expiry_date=valid_till, status="Issued",
                                       username=shown_name,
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
    ws_sync.sync_application_status(
        app, event_status="APPROVED", actor_type="DEPARTMENT", source="OFFICER_PORTAL",
        remarks=remark or f"Certificate {cert_no} issued",
        certificate_no=cert_no,
        certificate_uri=f"/assist/files/cert/{app.cert_token}.pdf",
    )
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
    form = app.form or {}
    shown_name = form.get("name") or es.full_name
    shown_father = form.get("relationshipName") or es.father_name or "-"
    shown_mobile = str(form.get("mobileNo") or es.mobile_number or "")
    shown_app_no = form.get("eseba_application_no") or app.application_no
    shown_office = form.get("eseba_office_name") or app.office
    shown_addr = ", ".join(filter(None, [
        f"House No. {form.get('presentHouseNo') or p['house_no']}" if (form.get("presentHouseNo") or p["house_no"]) else "",
        form.get("presentLocality") or p["locality"],
        form.get("presentPo") or p["po"],
        form.get("presentPs") or p["ps"],
    ]))
    rows = [("Application No.", shown_app_no),
            ("Service", catalog.ALL_SERVICES[app.service_code]["title"]),
            ("Applicant name", shown_name), ("Father's / Mother's name", shown_father),
            ("Mobile number", "******" + shown_mobile[-4:]),
            ("Address", shown_addr or f"{p['subdivision']}, {p['district']}"),
            ("Purpose", form.get("purpose", "-")),
            ("Submitted through", "WhatsApp (e-Seba Manipur)"),
            ("Submitted on", (app.submitted_at or datetime.utcnow()).strftime("%d-%m-%Y %H:%M") + " UTC"),
            ("Processing office", shown_office), ("Status", form.get("eseba_status") or STATUS_LABELS[app.status])]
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
