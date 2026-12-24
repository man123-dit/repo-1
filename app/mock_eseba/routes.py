"""Mock endpoints mirroring the e-Seba Manipur API handover docs AND real captured calls
from https://esebadepartment.mn.gov.in.

Auth & Registration:
  POST /api/Citizens/send-sms
  POST /api/Citizens/login/send-otp
  POST /api/Citizens/login/verify-otp
  POST /api/dashboard/track
  POST /api/Citizens/aadhaar/request-otp
  POST /api/Citizens/Citizen_Registration

Master data:
  GET  /api/Districts
  GET  /api/SubDivisions?districtId=...        (also /api/Subdivisions)
  GET  /api/Circle?subdivisionId=...
  GET  /api/Offices

UI Schema:
  POST /api/ui/schema/<service_id>

Revenue Department (JWT Bearer required):
  GET|POST /api/Revenues/preload/<service_id>?asid=...
  POST     /api/Revenues/regis/<service_id>?asid=...
  POST     /api/Revenues/address/<service_id>?asid=...
  POST     /api/Revenues/PrcDetails/<service_id>?asid=...
  POST     /api/Revenues/DomicileDetails/<service_id>?asid=...
  POST     /api/Revenues/IncomeDetails/<service_id>?asid=...
  POST     /api/Revenues/CasteDetails/<service_id>?asid=...
  POST     /api/Revenues/attachment/<service_id>?asid=...

Application submission, tracking & citizen views:
  POST /api/DepartmentApplicationProcess/rev/<service_id>?asid=...
  POST /api/DepartmentApplicationProcess/check-application
  POST /api/DepartmentApplicationProcess/Get-Pdf
  GET  /api/Services/returnedActive
  GET  /api/AppliedApplication/citizen
"""
import hashlib
import logging
import os
import random
import re
import secrets
import uuid
from datetime import date, datetime

from flask import Blueprint, g, jsonify, request

from ..extensions import db
from .auth import create_jwt, generate_otp, require_jwt, verify_and_pop_otp
from .models import (
    MockAddress,
    MockApplicationSubmission,
    MockAttachment,
    MockCasteDetail,
    MockCertificateIssued,
    MockCircle,
    MockCitizen,
    MockDepartment,
    MockDepartmentApplicationProcess,
    MockDistrict,
    MockDomicileDetail,
    MockIncomeDetail,
    MockOffice,
    MockPrcDetail,
    MockService,
    MockSubDivision,
    MockSubmissionProcess,
)
from .schemas import DOMICILE_SCHEMA

log = logging.getLogger(__name__)
bp = Blueprint("mock_eseba", __name__)

UPLOAD_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "mock_uploads")

SERVICE_DETAIL_MAP = {
    1: MockPrcDetail,
    2: MockDomicileDetail,
    3: MockIncomeDetail,
    4: MockCasteDetail,
}

# In-memory visitor counter for /api/dashboard/track
_VISITOR_COUNT = 3662823


def _is_valid_phone(phone: str) -> bool:
    return bool(re.fullmatch(r"\d{10}", phone))


def _is_valid_aadhaar(num: str) -> bool:
    return bool(re.fullmatch(r"\d{12}", num))


def _parse_date(val) -> date | None:
    if not val:
        return None
    if isinstance(val, date):
        return val
    try:
        return date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def _mask_aadhaar(num: str | None) -> str | None:
    if not num:
        return None
    clean = str(num).replace(" ", "").replace("-", "")
    return f"XXXX-XXXX-{clean[-4:]}" if len(clean) >= 4 else num


def _to_bool_str(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return "Yes" if val else "No"
    return str(val)


def _from_bool_str(val) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("true", "yes", "1"):
        return True
    if s in ("false", "no", "0"):
        return False
    return None


def _upsert_process(app_submission_id: int, service_id: int, step: str, status: str | None = None,
                    citizen_id: int | None = None, office_id: int | None = None,
                    circle_id: int | None = None, application_no: str | None = None):
    proc = MockSubmissionProcess.query.filter_by(app_submission_id=app_submission_id).first()
    svc = db.session.get(MockService, service_id)
    dept_id = svc.department_id if svc else 5
    if not proc:
        proc = MockSubmissionProcess(
            app_submission_id=app_submission_id,
            service_id=service_id,
            citizen_id=citizen_id,
            department_id=dept_id,
            office_id=office_id,
            circle_id=circle_id,
            application_no=application_no,
            step=str(step),
            status=status or "Pending",
            is_active=True,
        )
        db.session.add(proc)
    else:
        proc.step = str(step)
        if status is not None:
            proc.status = status
        if office_id is not None:
            proc.office_id = office_id
        if circle_id is not None:
            proc.circle_id = circle_id
        if application_no is not None:
            proc.application_no = application_no
    return proc


def _validate_owned_submission(service_id: int, asid_raw) -> tuple[MockApplicationSubmission | None, tuple | None]:
    svc = db.session.get(MockService, service_id)
    if not svc or not svc.is_active:
        return None, (jsonify({"success": False, "message": "Service validation failed"}), 400)
    try:
        asid = int(asid_raw) if asid_raw is not None and str(asid_raw).strip() != "" else None
    except (TypeError, ValueError):
        asid = None
    if not asid:
        return None, (jsonify({"success": False, "message": "Invalid AppSubmissionId"}), 200)
    sub = MockApplicationSubmission.query.filter_by(
        app_submission_id=asid,
        citizen_id=g.mock_citizen.citizen_id,
        service_id=service_id,
        is_active=True,
    ).first()
    if not sub:
        return None, (jsonify({"success": False, "message": "Invalid AppSubmissionId"}), 200)
    return sub, None


def _serialize_address(addr: MockAddress | None) -> dict:
    if not addr:
        return {
            "presentHouseNo": None, "presentLocality": None, "presentSubdivisionId": None,
            "presentDistrictId": None, "presentPincode": None, "presentPo": None,
            "presentPs": None, "presentCircle": None, "isSameAsPermanent": False,
            "permanentDistrictId": None, "permanentPo": None, "permanentHouseNo": None,
            "permanentLocality": None, "permanentSubdivisionId": None, "permanentPincode": None,
            "permanentPs": None, "permanentCircle": None, "assemblyConstituency": None,
        }
    return {
        "presentHouseNo": addr.present_house_no, "presentLocality": addr.present_locality,
        "presentSubdivisionId": addr.present_subdivision_id, "presentDistrictId": addr.present_district_id,
        "presentPincode": addr.present_pincode, "presentPo": addr.present_po,
        "presentPs": addr.present_ps, "presentCircle": addr.present_circle,
        "isSameAsPermanent": bool(addr.is_same_as_permanent),
        "permanentDistrictId": addr.permanent_district_id, "permanentPo": addr.permanent_po,
        "permanentHouseNo": addr.permanent_house_no, "permanentLocality": addr.permanent_locality,
        "permanentSubdivisionId": addr.permanent_subdivision_id, "permanentPincode": addr.permanent_pincode,
        "permanentPs": addr.permanent_ps, "permanentCircle": addr.permanent_circle,
        "assemblyConstituency": addr.assembly_constituency,
    }


def _serialize_detail(service_id: int, app_submission_id: int) -> dict | None:
    model = SERVICE_DETAIL_MAP.get(service_id)
    if not model:
        return None
    row = model.query.filter_by(app_submission_id=app_submission_id).first()
    if not row:
        return None
    out = {}
    for col in model.__table__.columns:
        if col.name in ("id", "app_submission_id", "updated_at"):
            continue
        val = getattr(row, col.name)
        if isinstance(val, (date, datetime)):
            val = val.isoformat()
        parts = col.name.split("_")
        out[parts[0] + "".join(p.capitalize() for p in parts[1:])] = val
    return out


# ==============================================================================
# 1. Authentication, SMS, Aadhaar & Registration
# ==============================================================================
@bp.post("/api/Citizens/send-sms")
def send_sms():
    body = request.get_json(silent=True) or {}
    phone = str(body.get("phoneNumber") or "").strip()
    if not _is_valid_phone(phone):
        return jsonify({"status": False, "msg": "Invalid phone number."}), 400
    otp = generate_otp(phone)
    msg_id = f"{datetime.now():%d%m%Y}{random.randint(10**12, 10**13 - 1)}manipursms-eSeba"
    log.info("MOCK send-sms OTP for %s: %s (msgId=%s)", phone, otp, body.get("msgId"))
    resp = jsonify({
        "status": True,
        "message": "Gateway response received.",
        "gatewayResponse": f"402,MsgID = {msg_id}\n",
    })
    resp.headers["X-Mock-Otp"] = otp
    return resp, 200


@bp.post("/api/Citizens/login/send-otp")
def send_otp():
    body = request.get_json(silent=True) or {}
    raw_phone = body.get("phoneNumber")
    if raw_phone is None or str(raw_phone).strip() == "":
        return jsonify({"status": False, "msg": "Phone number is required.", "data": None}), 400
    phone = str(raw_phone).strip()
    if not _is_valid_phone(phone):
        return jsonify({"status": False, "msg": "Invalid phone number.", "data": None}), 400

    citizen = MockCitizen.query.filter_by(mobile_number=phone).first()
    if not citizen:
        return jsonify({"status": False, "msg": "This mobile number is not registered.", "data": None}), 404
    if not citizen.is_active:
        return jsonify({"status": False, "msg": "Account is inactive.", "data": None}), 403

    otp = generate_otp(phone)
    log.info("MOCK eSMS OTP for %s: %s (valid 10 min)", phone, otp)
    resp = jsonify({"status": True, "msg": "OTP sent successfully.", "data": None})
    resp.headers["X-Mock-Otp"] = otp
    return resp, 200


@bp.post("/api/Citizens/login/verify-otp")
def verify_otp():
    body = request.get_json(silent=True) or {}
    raw_phone = body.get("phoneNumber")
    raw_otp = body.get("otp")
    if not raw_phone or not str(raw_phone).strip() or not raw_otp or not str(raw_otp).strip():
        return jsonify({"status": False, "msg": "Phone number and OTP are required."}), 400
    phone = str(raw_phone).strip()
    otp = str(raw_otp).strip()
    if not _is_valid_phone(phone):
        return jsonify({"status": False, "msg": "Invalid phone number."}), 400

    result = verify_and_pop_otp(phone, otp)
    if result == "missing":
        return jsonify({"status": False, "msg": "OTP not generated or expired."}), 400
    if result == "expired":
        return jsonify({"status": False, "msg": "OTP expired."}), 400
    if result == "invalid":
        return jsonify({"status": False, "msg": "Invalid OTP."}), 400

    citizen = MockCitizen.query.filter_by(mobile_number=phone).first()
    if not citizen:
        return jsonify({"status": True, "msg": "OTP verified for new registration."}), 200
    if not citizen.is_active:
        return jsonify({"status": False, "msg": "Account is inactive."}), 403

    citizen.updated_at = datetime.utcnow()
    db.session.commit()
    token = create_jwt(citizen)
    return jsonify({
        "status": True,
        "msg": "Login successful",
        "data": {
            "token": token,
            "name": citizen.full_name,
            "citizenId": citizen.citizen_id,
            "manipurCitizenId": citizen.manipur_citizen_id,
            "username": citizen.username,
            "photoPath": citizen.photo_path,
            "role": citizen.type,
        },
    }), 200


@bp.post("/api/dashboard/track")
def dashboard_track():
    global _VISITOR_COUNT
    _VISITOR_COUNT += 1
    body = request.get_json(silent=True) or {}
    return jsonify({
        "page": body.get("page", ""),
        "action": body.get("action", ""),
        "visitorCount": _VISITOR_COUNT,
        "time": datetime.now().strftime("%d-%m-%Y %H:%M:%S"),
    }), 200


@bp.post("/api/Citizens/aadhaar/request-otp")
def aadhaar_request_otp():
    body = request.get_json(silent=True) or {}
    num = str(body.get("aadhaarNumber") or "").strip()
    if not _is_valid_aadhaar(num):
        return jsonify({"status": False, "msg": "Invalid Aadhaar number.", "data": None}), 400
    return jsonify({
        "status": True,
        "msg": "OTP sent successfully.",
        "data": {
            "aadhar_number": num,
            "reference_id": secrets.token_hex(5).upper(),
            "transaction_id": "TXN" + secrets.token_hex(6).upper()[:11],
        },
    }), 200


@bp.post("/api/Citizens/Citizen_Registration")
def citizen_registration():
    body = request.get_json(silent=True) or {}
    mobile = str(body.get("mobileNumber") or "").strip()
    if not _is_valid_phone(mobile):
        return jsonify({"status": False, "msg": "Valid 10-digit mobileNumber is required."}), 400
    if MockCitizen.query.filter_by(mobile_number=mobile).first():
        return jsonify({"status": False, "msg": "Mobile number already registered."}), 409

    pw = str(body.get("passwordHash") or "")
    pw_hash = hashlib.sha256(pw.encode("utf-8")).hexdigest() if pw else ""
    now = datetime.utcnow()
    mci = f"MN{random.randint(1000000000, 1999999999)}"
    citizen = MockCitizen(
        manipur_citizen_id=mci,
        mobile_number=mobile,
        full_name=body.get("fullName") or f"{body.get('firstName', '')} {body.get('lastName', '')}".strip(),
        first_name=body.get("firstName"),
        middle_name=body.get("middleName"),
        last_name=body.get("lastName", ""),
        father_name=body.get("fatherName"),
        mother_name=body.get("motherName"),
        gender=body.get("gender"),
        marital_status=body.get("maritalStatus"),
        date_of_birth=_parse_date(body.get("dateOfBirth")),
        email=body.get("email"),
        aadhaar_no=body.get("aadharNumber"),
        religion=body.get("religion"),
        other_religion=body.get("otherReligion", ""),
        area=body.get("area"),
        username=body.get("username") or mobile,
        type=body.get("type", "citizen"),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.session.add(citizen)
    db.session.commit()

    return jsonify({
        "status": True,
        "msg": "Your account has been successfully registered",
        "data": {
            "CitizenId": citizen.citizen_id,
            "ManipurCitizenId": citizen.manipur_citizen_id,
            "MobileNumber": citizen.mobile_number,
            "FullName": citizen.full_name,
            "FatherName": citizen.father_name,
            "MotherName": citizen.mother_name,
            "Gender": citizen.gender,
            "MaritalStatus": citizen.marital_status,
            "DateOfBirth": citizen.date_of_birth.isoformat() if citizen.date_of_birth else None,
            "Email": citizen.email,
            "AadharNumber": citizen.aadhaar_no,
            "Religion": citizen.religion,
            "Area": citizen.area,
            "Caste": body.get("caste"),
            "PresentAddressLine": body.get("presentAddressLine"),
            "PresentCityTown": body.get("presentCityTown"),
            "PresentDistrictId": body.get("presentDistrictId"),
            "PermanentAddressLine": body.get("permanentAddressLine"),
            "PermanentCityTown": body.get("permanentCityTown"),
            "PermanentDistrictId": body.get("permanentDistrictId"),
            "IsSameAsPermanent": bool(body.get("isSameAsPermanent", True)),
            "PhotoPath": citizen.photo_path,
            "Deceased": bool(body.get("deceased", False)),
            "Username": citizen.username,
            "PasswordHash": pw_hash,
            "EnteredByUserId": citizen.citizen_id,
            "UpdatedByUserId": None,
            "CreatedAt": citizen.created_at.isoformat(),
            "UpdatedAt": citizen.updated_at.isoformat(),
            "IsActive": True,
            "Type": citizen.type,
            "CscId": body.get("cscId", ""),
            "PresentPo": body.get("presentPo"),
            "PresentPs": body.get("presentPs"),
            "PermanentPo": body.get("permanentPo"),
            "PermanentPs": body.get("permanentPs"),
            "Spouse": body.get("spouseName"),
            "OtherReligion": citizen.other_religion or "",
            "PresentPincode": body.get("presentPincode"),
            "PermanentPincode": body.get("permanentPincode"),
            "FirstName": citizen.first_name,
            "MiddleName": citizen.middle_name,
            "LastName": citizen.last_name or "",
            "PermanentCircleId": body.get("permanentCircleId"),
            "PermanentSubdivisionId": body.get("permanentSubDivisionId"),
            "PresentCircleId": body.get("presentCircleId"),
            "PresentSubdivisionId": body.get("presentSubDivisionId"),
        },
    }), 200


# ==============================================================================
# 2. Master Data & UI Schema
# ==============================================================================
@bp.get("/api/Districts")
def get_districts():
    rows = MockDistrict.query.filter_by(is_active=True).order_by(MockDistrict.name).all()
    return jsonify({
        "status": True,
        "msg": "Data fetched successfully",
        "data": [{"id": d.id, "name": d.name} for d in rows],
    }), 200


@bp.get("/api/SubDivisions")
@bp.get("/api/Subdivisions")
def get_subdivisions():
    district_id = request.args.get("districtId", type=int)
    q = MockSubDivision.query.filter_by(is_active=True)
    if district_id is not None:
        q = q.filter_by(district_id=district_id)
    rows = q.order_by(MockSubDivision.name).all()
    return jsonify({
        "status": True,
        "msg": "Data fetched successfully",
        "data": [{"id": s.id, "name": s.name} for s in rows],
    }), 200


@bp.get("/api/Circle")
def get_circles():
    subdivision_id = request.args.get("subdivisionId", type=int)
    q = MockCircle.query.filter_by(is_active=True)
    if subdivision_id is not None:
        q = q.filter_by(subdivision_id=subdivision_id)
    rows = q.order_by(MockCircle.name).all()
    return jsonify({
        "status": True,
        "msg": "Circles fetched by subdivision",
        "data": [{"id": c.id, "name": c.name} for c in rows],
    }), 200


@bp.get("/api/Offices")
def get_offices():
    rows = MockOffice.query.filter_by(is_active=True).order_by(MockOffice.name).all()
    return jsonify({
        "status": True,
        "msg": "Data fetched successfully",
        "data": [{"id": o.id, "name": o.name} for o in rows],
    }), 200


@bp.post("/api/ui/schema/<int:service_id>")
def get_ui_schema(service_id: int):
    if service_id == 2:
        return jsonify({
            "status": True,
            "msg": "Schema synchronized successfully.",
            "data": DOMICILE_SCHEMA,
        }), 200
    svc = db.session.get(MockService, service_id)
    if not svc:
        return jsonify({"status": False, "msg": "Service schema not found.", "data": None}), 404
    return jsonify({
        "status": True,
        "msg": "Schema synchronized successfully.",
        "data": {
            "serviceId": svc.service_id,
            "serviceName": svc.service_name,
            "title": f"Apply for {svc.service_name}",
            "load": f"/api/Revenues/preload/{svc.service_id}?",
            "sections": [],
        },
    }), 200


# ==============================================================================
# 3. Revenue Department APIs (JWT Bearer required)
# ==============================================================================
@bp.route("/api/Revenues/preload/<int:service_id>", methods=["GET", "POST"])
@require_jwt
def revenue_preload(service_id: int):
    svc = db.session.get(MockService, service_id)
    if not svc or not svc.is_active:
        return jsonify({"status": False, "msg": "Service validation error.", "data": None}), 400

    citizen: MockCitizen = g.mock_citizen
    asid_raw = request.args.get("asid")
    sub = None
    addr = None
    additional = None
    attachments = None
    step = "0"
    proc_status = None

    if asid_raw and str(asid_raw).strip():
        sub, err = _validate_owned_submission(service_id, asid_raw)
        if err:
            return jsonify({"status": False, "msg": "Application not found.", "data": None}), 404
        addr = MockAddress.query.filter_by(app_submission_id=sub.app_submission_id).first()
        additional = _serialize_detail(service_id, sub.app_submission_id)
        att_rows = MockAttachment.query.filter_by(app_submission_id=sub.app_submission_id).all()
        attachments = [
            {
                "attachmentId": a.attachment_id,
                "documentType": a.document_type,
                "documentName": a.document_name,
                "fileName": a.file_name,
                "filePath": a.file_path,
                "uploadedAt": a.uploaded_at.isoformat() if a.uploaded_at else None,
            }
            for a in att_rows
        ]
        proc = MockSubmissionProcess.query.filter_by(app_submission_id=sub.app_submission_id).first()
        if proc:
            step = proc.step
            proc_status = proc.status

    personal = {
        "salutation": sub.salutation if sub else None,
        "applicantName": sub.applicant_name if sub else citizen.full_name,
        "relationshipWithApplicant": sub.relationship_with_applicant if sub else None,
        "relationshipName": sub.relationship_name if sub else None,
        "email": sub.email if sub else citizen.email,
        "mobileNo": sub.mobile_no if sub else citizen.mobile_number,
        "aadhaarNo": _mask_aadhaar(sub.aadhaar_no if sub else citizen.aadhaar_no),
        "gender": sub.gender if sub else citizen.gender,
        "categoryProcess": sub.category_process if sub else None,
        "issuingAuthority": sub.issuing_authority if sub else None,
        "type": sub.type if sub else None,
        "submittedBy": sub.submitted_by if sub else None,
    }

    return jsonify({
        "status": True,
        "msg": "Preload fetched",
        "data": {
            "personalDetail": personal,
            "revenueAddress": _serialize_address(addr),
            "additionalDetails": additional,
            "attachments": attachments,
            "applicationProcess": {
                "serviceId": svc.service_id,
                "serviceName": svc.service_name,
                "step": step,
                "status": proc_status,
            },
        },
    }), 200


@bp.post("/api/Revenues/regis/<int:service_id>")
@require_jwt
def revenue_regis(service_id: int):
    svc = db.session.get(MockService, service_id)
    if not svc or not svc.is_active:
        return jsonify({"status": False, "msg": "Service validation failed", "data": None}), 400

    body = request.get_json(silent=True) or {}
    mobile = (body.get("mobileNo") or "").strip()
    if not mobile:
        return jsonify({"status": False, "msg": "Validation error: mobileNo is required.", "data": None}), 400

    citizen: MockCitizen = g.mock_citizen
    asid_raw = request.args.get("asid")
    if asid_raw and str(asid_raw).strip():
        sub, err = _validate_owned_submission(service_id, asid_raw)
        if err:
            return jsonify({"status": False, "msg": "Invalid AppSubmissionId", "data": None}), 404
        is_new = False
    else:
        sub = MockApplicationSubmission(
            citizen_id=citizen.citizen_id,
            service_id=service_id,
            mobile_no=mobile,
            entered_by_user_id=citizen.citizen_id,
            is_active=True,
        )
        db.session.add(sub)
        is_new = True

    submitted_by = body.get("submittedBy") or "Self"
    sub.salutation = body.get("salutation")
    sub.relationship_with_applicant = body.get("relationshipWithApplicant")
    sub.relationship_name = body.get("relationshipName")
    sub.email = body.get("email") or citizen.email
    sub.mobile_no = mobile
    sub.category_process = body.get("categoryProcess")
    sub.issuing_authority = body.get("issuingAuthority")
    sub.type = body.get("type") or "Citizen"
    sub.submitted_by = submitted_by
    sub.updated_by_user_id = citizen.citizen_id

    if submitted_by == "Self":
        sub.applicant_name = citizen.full_name
        sub.first_name = citizen.first_name
        sub.middle_name = citizen.middle_name
        sub.last_name = citizen.last_name
        sub.father_name = citizen.father_name
        sub.mother_name = citizen.mother_name
        sub.gender = citizen.gender
        sub.marital_status = citizen.marital_status
        sub.date_of_birth = citizen.date_of_birth
        sub.aadhaar_no = citizen.aadhaar_no
        sub.religion = citizen.religion
        sub.other_religion = citizen.other_religion
        sub.area = citizen.area
    else:
        sub.applicant_name = body.get("applicantName")
        sub.gender = body.get("gender")
        sub.aadhaar_no = body.get("aadhaarNo")

    db.session.flush()
    _upsert_process(sub.app_submission_id, service_id, step="1", status="Pending", citizen_id=citizen.citizen_id)
    db.session.commit()

    return jsonify({
        "status": True,
        "msg": "Revenue profile created successfully" if is_new else "Revenue profile updated successfully",
        "data": {
            "AppSubmissionId": sub.app_submission_id,
            "CitizenId": sub.citizen_id,
            "MobileNumber": sub.mobile_no,
            "FullName": sub.applicant_name,
            "FatherName": sub.father_name,
            "MotherName": sub.mother_name,
            "Gender": sub.gender,
            "MaritalStatus": sub.marital_status,
            "DateOfBirth": sub.date_of_birth.isoformat() if sub.date_of_birth else None,
            "Email": sub.email,
            "AadharNumber": sub.aadhaar_no,
            "Religion": sub.religion,
            "Area": sub.area,
            "IsSameAsPermanent": bool(sub.is_same_as_permanent),
            "EnteredByUserId": sub.entered_by_user_id,
            "UpdatedByUserId": sub.updated_by_user_id,
            "CreatedAt": sub.created_at.isoformat() if sub.created_at else None,
            "UpdatedAt": sub.updated_at.isoformat() if sub.updated_at else None,
            "IsActive": bool(sub.is_active),
            "OtherReligion": sub.other_religion or "",
            "ServiceId": sub.service_id,
            "FirstName": sub.first_name,
            "MiddleName": sub.middle_name,
            "LastName": sub.last_name or "",
            "ApplicationNo": sub.application_no,
            "Spouse": sub.spouse,
            "Salutation": sub.salutation,
            "RelationshipWithApplicant": sub.relationship_with_applicant,
            "RelationshipName": sub.relationship_name,
            "CategoryProcess": sub.category_process,
            "IssuingAuthority": sub.issuing_authority,
            "Type": sub.type,
            "SubmittedBy": sub.submitted_by,
        },
    }), 200


@bp.post("/api/Revenues/address/<int:service_id>")
@require_jwt
def revenue_address(service_id: int):
    body = request.get_json(silent=True) or {}
    asid_raw = request.args.get("asid") or body.get("asid") or body.get("AppSubmissionId")
    sub, err = _validate_owned_submission(service_id, asid_raw)
    if err:
        return err

    same = bool(body.get("isSameAsPermanent", False))
    addr = MockAddress.query.filter_by(app_submission_id=sub.app_submission_id).first()
    if not addr:
        addr = MockAddress(app_submission_id=sub.app_submission_id)
        db.session.add(addr)

    addr.present_house_no = body.get("presentHouseNo")
    addr.present_locality = body.get("presentLocality")
    addr.present_subdivision_id = int(body["presentSubdivisionId"]) if body.get("presentSubdivisionId") else None
    addr.present_district_id = int(body["presentDistrictId"]) if body.get("presentDistrictId") else None
    addr.present_pincode = body.get("presentPincode")
    addr.present_po = body.get("presentPo")
    addr.present_ps = body.get("presentPs")
    addr.present_circle = int(body["presentCircle"]) if body.get("presentCircle") else None
    addr.is_same_as_permanent = same

    if same:
        addr.permanent_house_no = addr.present_house_no
        addr.permanent_locality = addr.present_locality
        addr.permanent_subdivision_id = addr.present_subdivision_id
        addr.permanent_district_id = addr.present_district_id
        addr.permanent_pincode = addr.present_pincode
        addr.permanent_po = addr.present_po
        addr.permanent_ps = addr.present_ps
        addr.permanent_circle = addr.present_circle
    else:
        addr.permanent_house_no = body.get("permanentHouseNo")
        addr.permanent_locality = body.get("permanentLocality")
        addr.permanent_subdivision_id = int(body["permanentSubdivisionId"]) if body.get("permanentSubdivisionId") else None
        addr.permanent_district_id = int(body["permanentDistrictId"]) if body.get("permanentDistrictId") else None
        addr.permanent_pincode = body.get("permanentPincode")
        addr.permanent_po = body.get("permanentPo")
        addr.permanent_ps = body.get("permanentPs")
        addr.permanent_circle = int(body["permanentCircle"]) if body.get("permanentCircle") else None

    addr.assembly_constituency = body.get("assemblyConstituency")
    sub.is_same_as_permanent = same
    _upsert_process(sub.app_submission_id, service_id, step="2", circle_id=addr.present_circle)
    db.session.commit()

    return jsonify({"status": True, "msg": "Address saved successfully"}), 200


def _save_certificate_detail(service_id: int, model, field_map: list[tuple[str, str, bool]]):
    body = request.get_json(silent=True) or {}
    asid_raw = request.args.get("asid") or body.get("asid") or body.get("appSubmissionId") or body.get("AppSubmissionId")
    sub, err = _validate_owned_submission(service_id, asid_raw)
    if err:
        return err

    row = model.query.filter_by(app_submission_id=sub.app_submission_id).first()
    if not row:
        row = model(app_submission_id=sub.app_submission_id)
        db.session.add(row)

    for json_key, col_name, is_date in field_map:
        if json_key in body:
            raw = body[json_key]
            val = _parse_date(raw) if is_date else (_to_bool_str(raw) if isinstance(raw, bool) else raw)
            setattr(row, col_name, val)

    _upsert_process(sub.app_submission_id, service_id, step="3")
    db.session.commit()
    return sub, row


@bp.post("/api/Revenues/PrcDetails/<int:service_id>")
@require_jwt
def revenue_prc_details(service_id: int):
    res = _save_certificate_detail(service_id, MockPrcDetail, [
        ("epicNo", "epic_no", False), ("electoralNo", "electoral_no", False),
        ("dateOfBirth", "date_of_birth", True), ("purpose", "purpose", False),
        ("placeOfBirth", "place_of_birth", False), ("districtId", "district_id", False),
        ("otherPlace", "other_place", False), ("residingDate", "residing_date", True),
        ("stayingDuration", "staying_duration", False),
    ])
    if not isinstance(res, tuple):
        return res
    sub, _ = res
    return jsonify({"status": True, "msg": "Saved successfully", "data": {"AppSubmissionId": sub.app_submission_id}}), 200


@bp.post("/api/Revenues/DomicileDetails/<int:service_id>")
@require_jwt
def revenue_domicile_details(service_id: int):
    res = _save_certificate_detail(service_id, MockDomicileDetail, [
        ("epicNo", "epic_no", False), ("electoralNo", "electoral_no", False),
        ("issuedBefore", "issued_before", False), ("purpose", "purpose", False),
        ("type", "type", False), ("dateOfBirth", "date_of_birth", True),
        ("placeOfBirth", "place_of_birth", False), ("districtId", "district_id", False),
        ("otherPlace", "other_place", False), ("residingDate", "residing_date", True),
        ("stayingDuration", "staying_duration", False), ("ownerOfProperty", "owner_of_property", False),
        ("propertyDetail", "property_detail", False), ("residingDuration", "residing_duration", False),
        ("education", "education", False), ("examName", "exam_name", False),
        ("subjectName", "subject_name", False), ("boardUniversity", "board_university", False),
        ("yearOfPassing", "year_of_passing", False), ("certificateNo", "certificate_no", False),
    ])
    if not isinstance(res, tuple):
        return res
    sub, row = res
    return jsonify({
        "status": True,
        "msg": "Saved successfully",
        "data": {
            "DomicileId": row.id,
            "CitizenId": sub.citizen_id,
            "AppSubmissionId": sub.app_submission_id,
            "EpicNo": row.epic_no,
            "ElectoralNo": row.electoral_no,
            "IssuedBefore": _from_bool_str(row.issued_before),
            "Purpose": row.purpose,
            "Type": row.type,
            "DateOfBirth": row.date_of_birth.isoformat() if row.date_of_birth else None,
            "PlaceOfBirth": row.place_of_birth,
            "DistrictId": row.district_id,
            "OtherPlace": row.other_place,
            "ResidingDate": row.residing_date.isoformat() if row.residing_date else None,
            "StayingDuration": row.staying_duration,
            "OwnerOfProperty": _from_bool_str(row.owner_of_property),
            "PropertyDetail": row.property_detail,
            "ResidingDuration": _from_bool_str(row.residing_duration),
            "Education": _from_bool_str(row.education),
            "CreatedBy": sub.citizen_id,
            "UpdatedBy": None,
            "CreatedAt": row.updated_at.isoformat() if row.updated_at else None,
            "UpdatedAt": None,
            "ExamName": row.exam_name,
            "SubjectName": row.subject_name,
            "BoardUni": row.board_university,
            "PassedYear": row.year_of_passing,
            "CertNo": row.certificate_no,
            "Citizen": None,
        },
    }), 200


@bp.post("/api/Revenues/IncomeDetails/<int:service_id>")
@require_jwt
def revenue_income_details(service_id: int):
    res = _save_certificate_detail(service_id, MockIncomeDetail, [
        ("employerName", "employer_name", False), ("EmployerName", "employer_name", False),
        ("employerAddress", "employer_address", False), ("EmployerAddress", "employer_address", False),
        ("employerMobileNo", "employer_mobile_no", False), ("EmployerMobileNo", "employer_mobile_no", False),
        ("reason", "reason", False), ("Reason", "reason", False),
        ("occupation", "occupation", False), ("Occupation", "occupation", False),
        ("yearlyIncome", "yearly_income", False), ("YearlyIncome", "yearly_income", False),
        ("otherIncome", "other_income", False), ("OtherIncome", "other_income", False),
        ("otherIncomeDetail", "other_income_detail", False), ("OtherIncomeDetail", "other_income_detail", False),
        ("otherIncomeSource", "other_income_source", False), ("OtherIncomeSource", "other_income_source", False),
    ])
    if not isinstance(res, tuple):
        return res
    return jsonify({"status": True, "msg": "Income saved"}), 200


@bp.post("/api/Revenues/CasteDetails/<int:service_id>")
@require_jwt
def revenue_caste_details(service_id: int):
    res = _save_certificate_detail(service_id, MockCasteDetail, [
        ("dateOfBirth", "date_of_birth", True), ("purpose", "purpose", False),
        ("placeOfBirth", "place_of_birth", False), ("districtId", "district_id", False),
        ("otherPlace", "other_place", False), ("fatherName", "father_name", False),
        ("motherName", "mother_name", False), ("religion", "religion", False),
        ("otherReligion", "other_religion", False), ("clanName", "clan_name", False),
        ("tribe", "tribe", False), ("caste", "caste", False),
        ("subCaste", "sub_caste", False), ("subTribe", "sub_tribe", False),
        ("serialNo", "serial_no", False), ("certificateIssuance", "certificate_issuance", False),
        ("certificateHolderName", "certificate_holder_name", False),
        ("relationWithApplicant", "relation_with_applicant", False),
        ("certificateNo", "certificate_no", False), ("dateOfIssue", "date_of_issue", True),
        ("issuingAuthority", "issuing_authority", False),
    ])
    if not isinstance(res, tuple):
        return res
    sub, _ = res
    return jsonify({"status": True, "msg": "Saved successfully", "data": {"AppSubmissionId": sub.app_submission_id}}), 200


@bp.post("/api/Revenues/attachment/<int:service_id>")
@require_jwt
def revenue_attachment(service_id: int):
    uploaded = request.files.get("File") or request.files.get("file")
    if not uploaded or not uploaded.filename:
        return jsonify({"status": False, "msg": "Invalid file."}), 400

    asid_raw = request.args.get("asid")
    sub, err = _validate_owned_submission(service_id, asid_raw)
    if err:
        return err

    doc_name = (request.form.get("documentName") or uploaded.filename).strip()
    raw_doc_type = (request.form.get("docType") or request.form.get("doctype") or "").strip().replace(" ", "")
    if not raw_doc_type:
        return jsonify({"status": False, "msg": "docType is required."}), 400

    _, ext = os.path.splitext(uploaded.filename)
    ext = ext.lower()
    if raw_doc_type.lower() == "passport":
        if ext == ".pdf":
            return jsonify({"status": False, "msg": "PDF not allowed"}), 200
        if not ext:
            ext = ".png"

    now = datetime.utcnow()
    rel_dir = os.path.join("uploadDocs", "revenue_attachment", raw_doc_type, str(service_id), f"{now:%Y}", f"{now:%m}")
    abs_dir = os.path.join(UPLOAD_ROOT, rel_dir)
    os.makedirs(abs_dir, exist_ok=True)
    guid_name = f"{uuid.uuid4()}{ext}"
    uploaded.save(os.path.join(abs_dir, guid_name))
    file_path = "/files/" + os.path.join(rel_dir, guid_name).replace("\\", "/")

    MockAttachment.query.filter_by(app_submission_id=sub.app_submission_id, document_type=raw_doc_type).delete()
    att = MockAttachment(
        app_submission_id=sub.app_submission_id,
        document_type=raw_doc_type,
        document_name=doc_name,
        file_name=guid_name,
        file_path=file_path,
        uploaded_by_user_id=g.mock_citizen.citizen_id,
        uploaded_at=now,
    )
    db.session.add(att)
    db.session.commit()

    return jsonify({
        "status": True,
        "msg": "Uploaded successfully",
        "data": {
            "AttachmentId": att.attachment_id,
            "AppSubmissionId": sub.app_submission_id,
            "DocumentType": raw_doc_type,
            "FileName": guid_name,
            "FilePath": file_path,
            "UploadedByUserId": g.mock_citizen.citizen_id,
            "UploadedAt": now.isoformat(),
            "UpdatedByUserId": None,
            "UpdatedAt": now.isoformat(),
            "IsActive": True,
            "DocumentName": doc_name,
        },
    }), 200


# ==============================================================================
# 4. Final Submission, Status Tracking, Certificate PDF & Citizen Lists
# ==============================================================================
@bp.post("/api/DepartmentApplicationProcess/rev/<int:service_id>")
@require_jwt
def submit_revenue_application(service_id: int):
    body = request.get_json(silent=True) or {}
    asid_raw = request.args.get("asid") or body.get("asid") or body.get("AppSubmissionId")
    sub, err = _validate_owned_submission(service_id, asid_raw)
    if err:
        return err
    if not body.get("declarationAccept"):
        return jsonify({"status": False, "msg": "Declaration must be accepted.", "data": None}), 400

    office_id = int(body["officeId"]) if body.get("officeId") else None
    office = db.session.get(MockOffice, office_id) if office_id else None
    svc = db.session.get(MockService, service_id)
    dept = db.session.get(MockDepartment, svc.department_id) if svc else None

    if not sub.application_no:
        today = datetime.now().strftime("%Y%m%d")
        seq = MockDepartmentApplicationProcess.query.filter_by(service_id=service_id).count() + 100
        sub.application_no = f"{service_id}/{today}{seq}"

    now = datetime.utcnow()
    _upsert_process(
        sub.app_submission_id,
        service_id,
        step="3",
        status="Submitted",
        citizen_id=sub.citizen_id,
        office_id=office_id,
        application_no=sub.application_no,
    )
    db.session.add(MockDepartmentApplicationProcess(
        application_no=sub.application_no,
        app_submission_id=sub.app_submission_id,
        service_id=service_id,
        status="Submitted",
        notes="Acknowledgement receipt has been generated.",
        remarks="",
        created_at=now,
    ))
    db.session.commit()

    return jsonify({
        "status": True,
        "msg": "Application Submitted Successfully",
        "data": {
            "Message": "Revenue Application Submitted Successfully",
            "AppSubmissionId": sub.app_submission_id,
            "ApplicationNo": sub.application_no,
            "Status": "Submitted",
            "ServiceName": svc.service_name if svc else "",
            "ApplicantName": sub.applicant_name or "",
            "OfficeName": office.name if office else "",
            "Department": dept.department_id if dept else 5,
            "DepartmentName": dept.department_name if dept else "Revenue Department",
            "DateOfSubmission": now.date().isoformat(),
        },
    }), 200


@bp.post("/api/DepartmentApplicationProcess/check-application")
def check_application():
    body = request.get_json(silent=True) or {}
    app_no = body.get("ApplicationNo")
    if app_no is None or str(app_no).strip() == "":
        return jsonify({"success": False, "message": "Invalid application number."}), 200
    app_no = str(app_no).strip()

    proc = (
        MockDepartmentApplicationProcess.query.filter_by(application_no=app_no)
        .order_by(MockDepartmentApplicationProcess.created_at.desc())
        .first()
    )
    if not proc:
        return jsonify({"success": False, "message": "Application not found."}), 200

    sub = db.session.get(MockApplicationSubmission, proc.app_submission_id)
    svc = db.session.get(MockService, proc.service_id)
    dept = db.session.get(MockDepartment, svc.department_id) if svc else None

    return jsonify({
        "status": True,
        "msg": "Application found.",
        "data": {
            "ApplicationNo": proc.application_no,
            "ServiceName": svc.service_name if svc else "",
            "Department": dept.department_name if dept else "",
            "ApplicantName": sub.applicant_name if sub else "",
            "ApplicationDate": proc.created_at.date().isoformat() if proc.created_at else "",
            "Status": proc.status,
            "Notes": proc.notes or "",
            "Remarks": proc.remarks or "",
        },
    }), 200


@bp.post("/api/DepartmentApplicationProcess/Get-Pdf")
def get_signed_pdf():
    body = request.get_json(silent=True) or {}
    app_no = body.get("ApplicationNo")
    if app_no is None or str(app_no).strip() == "":
        return jsonify({"success": False, "message": "Invalid application number."}), 200
    app_no = str(app_no).strip()

    cert = MockCertificateIssued.query.filter_by(application_no=app_no).first()
    if not cert or not cert.digital_signed_pdf_path:
        return jsonify({
            "success": False,
            "message": "The requested application number is not available in the certificate issuance list.",
        }), 200

    return jsonify({
        "success": True,
        "message": "Pdf fetched sucessfully.",
        "data": cert.digital_signed_pdf_path,
    }), 200


@bp.get("/api/Services/returnedActive")
@require_jwt
def returned_active():
    rows = MockSubmissionProcess.query.filter_by(
        citizen_id=g.mock_citizen.citizen_id, status="Returned", is_active=True
    ).all()
    if not rows:
        return jsonify({
            "status": True,
            "msg": "Returned applications (multiple per service) fetched successfully.",
            "data": None,
        }), 200
    return jsonify({
        "status": True,
        "msg": "Returned applications (multiple per service) fetched successfully.",
        "data": [
            {
                "ProcessId": r.id,
                "CitizenId": r.citizen_id,
                "ServiceId": r.service_id,
                "AppSubmissionId": r.app_submission_id,
                "Step": r.step,
                "Status": r.status,
                "ApplicationNo": r.application_no,
            }
            for r in rows
        ],
    }), 200


@bp.get("/api/AppliedApplication/citizen")
@require_jwt
def applied_applications_citizen():
    rows = MockSubmissionProcess.query.filter_by(
        citizen_id=g.mock_citizen.citizen_id, is_active=True
    ).order_by(MockSubmissionProcess.updated_at.desc()).all()
    data = []
    for r in rows:
        svc = db.session.get(MockService, r.service_id)
        data.append({
            "ProcessId": r.id,
            "CitizenId": r.citizen_id,
            "ServiceId": r.service_id,
            "AppSubmissionId": r.app_submission_id,
            "Step": r.step,
            "Status": r.status,
            "ServiceName": svc.service_name if svc else "",
            "CreatedAt": r.created_at.isoformat() if r.created_at else None,
            "UpdatedAt": r.updated_at.isoformat() if r.updated_at else None,
            "IsActive": bool(r.is_active),
            "ApplicationNo": r.application_no,
            "OfficeId": r.office_id,
            "DepartmentId": r.department_id,
            "CircleId": r.circle_id,
            "Other2": None,
            "AppSubmission": None,
            "Citizen": None,
            "Department": None,
            "DepartmentApplicationProcesses": [],
            "Office": None,
            "Service": None,
        })
    return jsonify({
        "status": True,
        "msg": "All services retrieved successfully.",
        "data": data,
    }), 200


@bp.get("/api/Services/active")
@require_jwt
def active_services():
    citizen_id = g.mock_citizen.citizen_id
    services = MockService.query.filter_by(is_active=True).order_by(MockService.service_id).all()
    procs = MockSubmissionProcess.query.filter_by(citizen_id=citizen_id, is_active=True).all()
    proc_by_svc = {p.service_id: p for p in procs}

    grouped: dict[str, list] = {}
    for svc in services:
        dept = db.session.get(MockDepartment, svc.department_id)
        dept_name = dept.department_name if dept else "Revenue Department"
        proc = proc_by_svc.get(svc.service_id)
        dept_proc = (
            MockDepartmentApplicationProcess.query.filter_by(
                app_submission_id=proc.app_submission_id
            ).first()
            if proc
            else None
        )
        is_applied = proc is not None
        grouped.setdefault(dept_name, []).append({
            "ServiceId": svc.service_id,
            "ServiceCode": f"REV{svc.service_id:02d}",
            "ServiceName": svc.service_name,
            "DepartmentId": svc.department_id,
            "DepartmentName": dept_name,
            "OfficeId": proc.office_id if proc else None,
            "Active": True,
            "asid": proc.app_submission_id if proc else None,
            "IsApplied": is_applied,
            "ApplicationNo": proc.application_no if proc else None,
            "ApplicationStatus": proc.status if proc else None,
            "ApplicationStep": int(proc.step) if proc and str(proc.step).isdigit() else (proc.step if proc else None),
            "Notes": dept_proc.notes if dept_proc else None,
            "Remarks": dept_proc.remarks if dept_proc else None,
            "seekingCertificates": None,
            "seekingTakenCount": 0,
            "totalSeekingCount": 0,
            "remainingSeekingCount": 0,
            "CanApply": True,
            "IsExceed": False,
        })

    return jsonify({
        "status": True,
        "msg": "Active services with application status fetched successfully.",
        "data": grouped,
    }), 200


@bp.get("/api/AppliedApplication/applied")
@require_jwt
def applied_applications():
    rows = MockSubmissionProcess.query.filter(
        MockSubmissionProcess.citizen_id == g.mock_citizen.citizen_id,
        MockSubmissionProcess.is_active.is_(True),
        MockSubmissionProcess.application_no.isnot(None),
    ).order_by(MockSubmissionProcess.updated_at.desc()).all()

    if not rows:
        return jsonify({
            "status": False,
            "msg": "No applied applications found.",
            "data": None,
        }), 200

    data = []
    for r in rows:
        svc = db.session.get(MockService, r.service_id)
        dept = db.session.get(MockDepartment, r.department_id)
        office = db.session.get(MockOffice, r.office_id) if r.office_id else None
        sub = db.session.get(MockApplicationSubmission, r.app_submission_id)
        dept_proc = MockDepartmentApplicationProcess.query.filter_by(
            app_submission_id=r.app_submission_id
        ).first()
        data.append({
            "ApplicationNo": r.application_no,
            "CitizenId": r.citizen_id,
            "ApplicationDate": r.created_at.date().isoformat() if r.created_at else None,
            "Status": r.status,
            "Notes": dept_proc.notes if dept_proc else None,
            "UpdatedAt": r.updated_at.isoformat() if r.updated_at else None,
            "CreatedAt": r.created_at.isoformat() if r.created_at else None,
            "Remarks": dept_proc.remarks if dept_proc else None,
            "OfficeName": office.name if office else "",
            "NewOfficeName": None,
            "DepartmentName": dept.department_name if dept else "",
            "ServiceName": svc.service_name if svc else "",
            "ApplicantName": sub.applicant_name if sub else g.mock_citizen.full_name,
        })

    return jsonify({
        "status": True,
        "msg": "Applied applications retrieved successfully.",
        "data": data,
    }), 200
