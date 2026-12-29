"""HTTP client & parameter mappers for the e-Seba Manipur Department APIs.

Base URL is configured via ESEBA_BASE_URL in .env:
  - Local mock sandbox:  http://localhost:5000
  - Live production:     https://esebadepartment.mn.gov.in
"""
from datetime import date

import requests
from flask import current_app

# Map internal /assist service codes -> real e-Seba serviceId (DepartmentId = 5, Revenue)
SERVICE_ID_MAP = {
    "PRC": 1,
    "DOM": 2,
    "INC": 3,
    "OBC": 4,
}

# Exact e-Seba upload docType keys (from /api/ui/schema/{1,2,3,4}), with fallback mapping for older PoC rows
DOC_TYPE_MAP = {
    "passPort": "passPort",
    "voterId": "voterId",
    "idProof": "idProof",
    "landDoc": "landDoc",
    "salarySlipOfParent": "salarySlipOfParent",
    "salarySlip": "salarySlip",
    "bankSlipOfParent": "bankSlipOfParent",
    "pensionBook": "pensionBook",
    "selfDeclaration": "selfDeclaration",
    "unemploymentOrOccupation": "unemploymentOrOccupation",
    "otherDoc1": "otherDoc1",
    "otherDoc2": "otherDoc2",
    "otherDoc3": "otherDoc3",
    "photo": "passPort",
    "voter_id": "voterId",
    "id_proof": "idProof",
    "jamabandi_patta": "landDoc",
    "income_proof": "otherDoc1",
}

DOC_NAME_MAP = {
    "passPort": "Passport",
    "voterId": "Voter ID",
    "idProof": "Identity Proof",
    "landDoc": "Land Document",
    "salarySlipOfParent": "Salary slip of parent",
    "salarySlip": "Salary slip of parents",
    "bankSlipOfParent": "Bank slip of parent",
    "pensionBook": "Photocopy of pension book with latest bank slip of parent",
    "selfDeclaration": "Self declaration of not belonging to creamy layer",
    "unemploymentOrOccupation": "Unemployment or Occupation Certificate",
    "otherDoc1": "Other Document 1",
    "otherDoc2": "Other Document 2",
    "otherDoc3": "Other Document 3",
}


class EsebaApiError(RuntimeError):
    """Raised when an e-Seba API call returns a network error or unexpected failure."""


class EsebaClient:
    def __init__(self, base_url: str | None = None, timeout: int | None = None, session=None, on_log=None):
        self.base_url = (base_url or current_app.config["ESEBA_BASE_URL"]).rstrip("/")
        self.timeout = timeout or current_app.config.get("ESEBA_API_TIMEOUT", 15)
        self.session = session or requests.Session()
        self.on_log = on_log

    def _headers(self, token: str | None = None, is_json: bool = True) -> dict:
        h = {}
        if is_json:
            h["Content-Type"] = "application/json"
        if token:
            h["Authorization"] = f"Bearer {token}"
        return h

    def _emit_log(self, step: str, method: str, path: str, http_status: int | None, ok: bool,
                  req_payload=None, resp_payload=None):
        if self.on_log:
            try:
                self.on_log(step=step, method=method, endpoint=path, http_status=http_status,
                            ok=ok, request_payload=req_payload, response_payload=resp_payload)
            except Exception:
                pass

    def _request(self, method: str, path: str, step: str = "api", **kwargs) -> dict:
        url = f"{self.base_url}{path}"
        kwargs.setdefault("timeout", self.timeout)
        req_payload = kwargs.get("json") if "json" in kwargs else kwargs.get("data")
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            self._emit_log(step, method, path, None, False, req_payload, {"error": str(exc)})
            raise EsebaApiError(f"e-Seba request failed ({method} {path}): {exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            self._emit_log(step, method, path, resp.status_code, False, req_payload, {"error": "non-json"})
            raise EsebaApiError(f"Non-JSON response ({resp.status_code}) from {path}") from exc
        if resp.status_code >= 400:
            self._emit_log(step, method, path, resp.status_code, False, req_payload, data)
            msg = data.get("msg") or data.get("message") or resp.reason
            raise EsebaApiError(f"e-Seba API error ({resp.status_code}) on {path}: {msg}")
        ok = bool(data.get("status", data.get("success", True)))
        self._emit_log(step, method, path, resp.status_code, ok, req_payload, data)
        return data

    # -------- Auth & onboarding --------
    def send_sms(self, phone_number: str, msg_id: str = "1") -> dict:
        return self._request("POST", "/api/Citizens/send-sms", json={"phoneNumber": phone_number, "msgId": msg_id},
                             headers=self._headers())

    def send_otp(self, phone_number: str) -> tuple[dict, str | None]:
        url = f"{self.base_url}/api/Citizens/login/send-otp"
        resp = self.session.post(url, json={"phoneNumber": phone_number}, headers=self._headers(), timeout=self.timeout)
        data = resp.json()
        if resp.status_code >= 400:
            raise EsebaApiError(data.get("msg") or data.get("message") or resp.reason)
        return data, resp.headers.get("X-Mock-Otp")

    def verify_otp(self, phone_number: str, otp: str) -> dict:
        return self._request("POST", "/api/Citizens/login/verify-otp",
                             json={"phoneNumber": phone_number, "otp": otp}, headers=self._headers())

    def login_password(self, username: str, password: str) -> dict:
        """Authenticate via username/password on staging (POST /api/Citizens/login)."""
        url = f"{self.base_url}/api/Citizens/login"
        safe_req = {"username": username, "password": "<REDACTED>"}
        try:
            resp = self.session.post(url, json={"username": username, "password": password},
                                     headers=self._headers(), timeout=self.timeout)
        except requests.RequestException as exc:
            self._emit_log("login", "POST", "/api/Citizens/login", None, False, safe_req, {"error": str(exc)})
            raise EsebaApiError(f"e-Seba login request failed: {exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            self._emit_log("login", "POST", "/api/Citizens/login", resp.status_code, False, safe_req,
                           {"error": "non-json"})
            raise EsebaApiError(f"Non-JSON response ({resp.status_code}) from /api/Citizens/login") from exc
        safe_data = dict(data)
        if isinstance(safe_data.get("data"), dict):
            d_copy = dict(safe_data["data"])
            if "token" in d_copy:
                d_copy["token"] = "<REDACTED>"
            safe_data["data"] = d_copy
        ok = resp.status_code < 400 and bool(data.get("status", False))
        self._emit_log("login", "POST", "/api/Citizens/login", resp.status_code, ok, safe_req, safe_data)
        if not ok:
            raise EsebaApiError(f"e-Seba login failed ({resp.status_code}): {data.get('msg') or resp.reason}")
        return data

    def register_citizen(self, payload: dict) -> dict:
        return self._request("POST", "/api/Citizens/Citizen_Registration", json=payload, headers=self._headers())

    def request_aadhaar_otp(self, aadhaar_number: str) -> dict:
        return self._request("POST", "/api/Citizens/aadhaar/request-otp",
                             json={"aadhaarNumber": aadhaar_number}, headers=self._headers())

    # -------- Masters & schema --------
    def get_districts(self) -> dict:
        return self._request("GET", "/api/Districts")

    def get_subdivisions(self, district_id: int) -> dict:
        return self._request("GET", "/api/SubDivisions", params={"districtId": district_id})

    def get_circles(self, subdivision_id: int) -> dict:
        return self._request("GET", "/api/Circle", params={"subdivisionId": subdivision_id})

    def get_offices(self, service_id: int | None = None, asid: int | None = None) -> dict:
        params = {}
        if service_id is not None:
            params["serviceid"] = service_id
        if asid is not None:
            params["asid"] = asid
        return self._request("GET", "/api/Offices", params=params or None)

    def get_ui_schema(self, service_id: int) -> dict:
        return self._request("POST", f"/api/ui/schema/{service_id}", json={}, headers=self._headers())

    # -------- Revenue Department (JWT required) --------
    def preload(self, service_id: int, token: str, asid: int | None = None) -> dict:
        params = {"asid": asid} if asid else {}
        return self._request("GET", f"/api/Revenues/preload/{service_id}", step="preload", params=params,
                             headers=self._headers(token, is_json=False))

    def save_regis(self, service_id: int, token: str, payload: dict, asid: int | None = None) -> dict:
        params = {"asid": asid} if asid else {}
        return self._request("POST", f"/api/Revenues/regis/{service_id}", step="regis", params=params, json=payload,
                             headers=self._headers(token))

    def save_address(self, service_id: int, token: str, asid: int, payload: dict) -> dict:
        body = {"asid": asid, "AppSubmissionId": asid, **payload}
        return self._request("POST", f"/api/Revenues/address/{service_id}", step="address", params={"asid": asid}, json=body,
                             headers=self._headers(token))

    def save_prc_details(self, service_id: int, token: str, asid: int, payload: dict) -> dict:
        body = {"asid": asid, "AppSubmissionId": asid, **payload}
        return self._request("POST", f"/api/Revenues/PrcDetails/{service_id}", step="details", params={"asid": asid}, json=body,
                             headers=self._headers(token))

    def save_domicile_details(self, service_id: int, token: str, asid: int, payload: dict) -> dict:
        body = {"asid": asid, "AppSubmissionId": asid, **payload}
        return self._request("POST", f"/api/Revenues/DomicileDetails/{service_id}", step="details", params={"asid": asid}, json=body,
                             headers=self._headers(token))

    def save_income_details(self, service_id: int, token: str, asid: int, payload: dict) -> dict:
        body = {"asid": asid, "AppSubmissionId": asid, **payload}
        return self._request("POST", f"/api/Revenues/IncomeDetails/{service_id}", step="details", params={"asid": asid}, json=body,
                             headers=self._headers(token))

    def save_caste_details(self, service_id: int, token: str, asid: int, payload: dict) -> dict:
        body = {"asid": asid, "AppSubmissionId": asid, **payload}
        return self._request("POST", f"/api/Revenues/CasteDetails/{service_id}", step="details", params={"asid": asid}, json=body,
                             headers=self._headers(token))

    def upload_attachment(self, service_id: int, token: str, asid: int, doc_type: str,
                          doc_name: str, filename: str, content: bytes, mimetype: str | None = None) -> dict:
        files = {"File": (filename, content, mimetype or "application/octet-stream")}
        form = {"documentName": doc_name, "doctype": doc_type}
        return self._request("POST", f"/api/Revenues/attachment/{service_id}", step="attachment", params={"asid": asid},
                             data=form, files=files, headers=self._headers(token, is_json=False))

    def submit_revenue_application(self, service_id: int, token: str, asid: int, payload: dict) -> dict:
        body = {"asid": asid, "AppSubmissionId": asid, **payload}
        return self._request("POST", f"/api/DepartmentApplicationProcess/rev/{service_id}", step="submit",
                             params={"asid": asid}, json=body, headers=self._headers(token))

    # -------- Status, PDF & citizen lists --------
    def check_application(self, application_no: str) -> dict:
        return self._request("POST", "/api/DepartmentApplicationProcess/check-application", step="status",
                             json={"ApplicationNo": application_no}, headers=self._headers())

    def get_signed_pdf(self, application_no: str) -> dict:
        return self._request("POST", "/api/DepartmentApplicationProcess/Get-Pdf", step="pdf",
                             json={"ApplicationNo": application_no}, headers=self._headers())

    def get_active_services(self, token: str) -> dict:
        return self._request("GET", "/api/Services/active", step="services", headers=self._headers(token, is_json=False))

    def get_applied_applications_summary(self, token: str) -> list:
        res = self._request("GET", "/api/AppliedApplication/applied", step="applied", headers=self._headers(token, is_json=False))
        return res.get("data") or []

    def get_applied_applications(self, token: str) -> list:
        res = self._request("GET", "/api/AppliedApplication/citizen", step="list", headers=self._headers(token, is_json=False))
        return res.get("data") or []

    def get_returned_active(self, token: str) -> list:
        res = self._request("GET", "/api/Services/returnedActive", step="returned", headers=self._headers(token, is_json=False))
        return res.get("data") or []


# ==============================================================================
# Pure parameter mappers: /assist citizen profile + form -> e-Seba API payloads
# ==============================================================================
def _iso_date(val) -> str | None:
    if not val:
        return None
    if isinstance(val, date):
        return val.isoformat()
    s = str(val).strip()
    if len(s) == 10 and s[2] == "-" and s[5] == "-":  # DD-MM-YYYY -> YYYY-MM-DD
        d, m, y = s.split("-")
        return f"{y}-{m}-{d}"
    return s[:10]


def build_regis_payload(es_citizen, form: dict) -> dict:
    gender = form.get("gender") or es_citizen.gender or "Male"
    salutation = form.get("salutation") or ("Mr." if gender == "Male" else "Ms.")
    return {
        "salutation": salutation,
        "applicantName": form.get("name") or es_citizen.full_name or "",
        "relationshipWithApplicant": form.get("relationshipWithApplicant") or "Father",
        "relationshipName": form.get("relationshipName") or es_citizen.father_name or "",
        "gender": gender,
        "mobileNo": str(form.get("mobileNo") or es_citizen.mobile_number or "")[-10:],
        "submittedBy": form.get("submittedBy") or "Self",
        "email": form.get("email") or getattr(es_citizen, "email", None) or f"{es_citizen.manipur_citizen_id.lower()}@example.com",
        "issuingAuthority": form.get("issuingAuthority") or "",
    }


def build_address_payload(es_citizen, form: dict, default_circle_id: int = 31) -> dict:
    return {
        "presentDistrictId": str(form.get("presentDistrictId") or es_citizen.permanent_district_id or 5),
        "presentSubdivisionId": str(form.get("presentSubdivisionId") or es_citizen.permanent_subdivision_id or 18),
        "presentCircle": str(form.get("presentCircle") or default_circle_id),
        "presentLocality": form.get("presentLocality") or es_citizen.permanent_address_line or "",
        "presentHouseNo": form.get("presentHouseNo") or es_citizen.house_no or "",
        "presentPincode": form.get("presentPincode") or es_citizen.permanent_pincode or "",
        "presentPo": form.get("presentPo") or es_citizen.permanent_po or "",
        "presentPs": form.get("presentPs") or es_citizen.permanent_ps or "",
    }


def _as_bool(val, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("yes", "true", "1")


def build_domicile_payload(es_citizen, form: dict) -> dict:
    place = form.get("birth_place") or "Manipur"
    residing_date = _iso_date(form.get("residingDate")) or _iso_date(es_citizen.date_of_birth) or "2000-01-01"
    dist_raw = form.get("districtId") or es_citizen.permanent_district_id or 1
    return {
        "epicNo": form.get("epic") or es_citizen.epic_no or form.get("epicNo") or "",
        "electoralNo": form.get("serial_no") or "",
        "issuedBefore": _as_bool(form.get("issuedBefore"), False),
        "purpose": form.get("purpose") or "",
        "type": form.get("domicileType") or "Birth",
        "dateOfBirth": _iso_date(es_citizen.date_of_birth),
        "placeOfBirth": place,
        "districtId": int(dist_raw) if place == "Manipur" and str(dist_raw).isdigit() else None,
        "otherPlace": form.get("otherPlace") if place == "Other" else None,
        "residingDate": residing_date,
        "stayingDuration": str(form.get("stayingDuration") or "10"),
        "ownerOfProperty": _as_bool(form.get("ownerOfProperty"), False),
        "propertyDetail": form.get("propertyDetail"),
        "residingDuration": _as_bool(form.get("residingDuration"), True),
        "education": _as_bool(form.get("education"), False),
        "examName": form.get("examName"),
        "boardUniversity": form.get("boardUniversity"),
        "certificateNo": form.get("certificateNo"),
        "subjectName": form.get("subjectName"),
        "yearOfPassing": form.get("yearOfPassing"),
    }


def build_prc_payload(es_citizen, form: dict) -> dict:
    place = form.get("birth_place") or "Manipur"
    dist_raw = form.get("districtId") or es_citizen.permanent_district_id or 1
    return {
        "epicNo": form.get("epic") or form.get("epicNo") or es_citizen.epic_no or "",
        "electoralNo": form.get("serial_no") or "",
        "dateOfBirth": _iso_date(form.get("dob")) or _iso_date(es_citizen.date_of_birth),
        "purpose": form.get("purpose") or "",
        "placeOfBirth": place,
        "districtId": int(dist_raw) if place == "Manipur" and str(dist_raw).isdigit() else None,
        "otherPlace": form.get("otherPlace") if place == "Other" else None,
        "residingDate": _iso_date(form.get("residingDate")) or _iso_date(es_citizen.date_of_birth) or "2000-01-01",
        "stayingDuration": str(form.get("stayingDuration") or "10"),
    }


def build_obc_payload(es_citizen, form: dict) -> dict:
    """Matches live production /api/Revenues/CasteDetails/4 payload."""
    place = form.get("birth_place") or "Manipur"
    dist_raw = form.get("districtId") or es_citizen.permanent_district_id or 1
    issued = form.get("certificateIssuance") or "No"
    is_yes = str(issued).strip().lower() == "yes"
    return {
        "dateOfBirth": _iso_date(form.get("dob")) or _iso_date(es_citizen.date_of_birth),
        "placeOfBirth": place,
        "districtId": int(dist_raw) if place == "Manipur" and str(dist_raw).isdigit() else None,
        "otherPlace": form.get("otherPlace") if place == "Other" else None,
        "purpose": form.get("purpose") or "",
        "fatherName": form.get("fatherName") or es_citizen.father_name or "",
        "motherName": form.get("motherName") or es_citizen.mother_name or "",
        "religion": form.get("religion") or es_citizen.religion or "Hinduism",
        "caste": "OBC",
        "subCaste": form.get("subCaste") or "",
        "serialNo": form.get("serialNo") or "",
        "certificateIssuance": "Yes" if is_yes else "No",
        "certificateHolderName": form.get("certificateHolderName") or "" if is_yes else "",
        "relationWithApplicant": form.get("relationWithApplicant") or "" if is_yes else "",
        "certificateNo": form.get("certificateNo") or "" if is_yes else "",
        "issuingAuthority": form.get("obcIssuingAuthority") or form.get("issuingAuthority") or "" if is_yes else "",
        "dateOfIssue": _iso_date(form.get("dateOfIssue")) if is_yes else None,
    }


def build_income_payload(form: dict) -> dict:
    """Matches live production: camelCase keys + boolean otherIncome."""
    other = _as_bool(form.get("otherIncome"), False)
    return {
        "reason": form.get("purpose") or "",
        "occupation": form.get("occupation") or "",
        "yearlyIncome": str(form.get("income") or "0"),
        "otherIncome": other,
        "otherIncomeDetail": form.get("otherIncomeDetail") or "",
        "otherIncomeSource": form.get("otherIncomeSource") or "",
        "employerName": form.get("employerName") or "",
        "employerAddress": form.get("employerAddress") or "",
        "employerMobileNo": form.get("employerMobileNo") or "",
    }


def normalize_status_response(res: dict) -> dict | None:
    """Normalize both live (status/msg + PascalCase) and legacy (success/message + camelCase) responses."""
    ok = res.get("status") if "status" in res else res.get("success")
    d = res.get("data")
    if not ok or not isinstance(d, dict):
        return None
    return {
        "application_no": d.get("ApplicationNo") or d.get("applicationNo") or "",
        "service_name": d.get("ServiceName") or d.get("serviceName") or "",
        "department": d.get("Department") or d.get("department") or "",
        "applicant_name": d.get("ApplicantName") or d.get("applicantName") or "",
        "application_date": d.get("ApplicationDate") or d.get("applicationDate") or "",
        "status": d.get("Status") or d.get("status") or "",
        "notes": d.get("Notes") or d.get("notes") or "",
        "remarks": d.get("Remarks") or d.get("remarks") or "",
    }


def build_submit_payload(office_id: int, declared: bool, uploaded_refs: dict | None = None) -> dict:
    payload = {
        "officeId": str(office_id),
        "declarationAccept": bool(declared),
    }
    if uploaded_refs:
        payload.update(uploaded_refs)
    return payload
