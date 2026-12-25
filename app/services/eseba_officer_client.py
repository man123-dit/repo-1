"""HTTP client for the e-Seba Manipur Department / Officer Portal (ASP.NET MVC).

Captured from the staging Department Portal (http://localhost on VM 10.200.1.136).
Unlike the Citizen Portal (JWT JSON REST API), the Officer Portal uses:
  - Cookie sessions
  - HTML form POSTs with a scraped __RequestVerificationToken (CSRF)
  - 302 redirects on success
  - SignalR (SignerDigitalHub) + JSON POST /Revenue/SignPDF for DSC signing

Base URL is configured via ESEBA_OFFICER_BASE_URL in .env.
"""
import re
from typing import Any

import requests
from flask import current_app

# Exact status dropdown values captured from <select id="statusSelect">
DOMICILE_STATUS_OPTIONS = (
    "Verified and Forwarded to ADC",
    "Verified and Forwarded to DC",
    "Forwarded to SDC",
    "Forwarded to SDC(HQ)",
    "Application Approved",
    "Returned to Applicant",
    "Rejected",
)

INCOME_STATUS_OPTIONS = (
    "Forward to SDC",  # Note: "Forward" (not "Forwarded") on Income
    "Application Approved",
    "Returned to Applicant",
    "Rejected",
)

STATUS_OPTIONS_BY_SERVICE = {
    "DOM": DOMICILE_STATUS_OPTIONS,
    "INC": INCOME_STATUS_OPTIONS,
}

# List view paths by service code
LIST_PATHS = {
    "PRC": "/Revenue/UploadPrcCertView",
    "DOM": "/Revenue/UploadDomicileCertView",
    "INC": "/Revenue/UploadIncomeCertView",
    "OBC": "/Revenue/UploadObcCertView",
    "SC": "/Revenue/UploadScCertView",
    "ST": "/Revenue/UploadStCertView",
}

# Exact server paths (preserving real typos in e-Seba's ASP.NET MVC controllers)
SERVICE_PATHS = {
    "DOM": {
        "details": "/CitizenDetails/DomicileDetails/{id}",
        "update_status": "/CitizenDetails/DomicileUpdateStatus",
        "undo_status": "/CitizenDetails/DomileUndoStatus",   # exact server typo (missing 'c')
        "edit": "/CitizenDetails/DomicleEdit",               # exact server typo (missing 'i')
    },
    "INC": {
        "details": "/CitizenDetails/IncomeDetails/{id}",
        "update_status": "/CitizenDetails/IncomeUpdateStatus",
        "undo_status": "/CitizenDetails/UndoStatus",
        "edit": "/CitizenDetails/IncomeEdit",
    },
}

_CSRF_RE = re.compile(
    r'name=["\']__RequestVerificationToken["\'][^>]*value=["\']([^"\']+)["\']',
    re.I,
)
_SELECT_STATUS_RE = re.compile(
    r'<select[^>]*id=["\']statusSelect["\'][^>]*>(.*?)</select>',
    re.I | re.S,
)
_OPTION_RE = re.compile(r'<option[^>]*value=["\']([^"\']*)["\'][^>]*>(.*?)</option>', re.I | re.S)


def extract_csrf_token(html: str) -> str | None:
    """Extract ASP.NET __RequestVerificationToken from an HTML page."""
    if not html:
        return None
    m = _CSRF_RE.search(html)
    return m.group(1) if m else None


def extract_status_options(html: str) -> list[dict[str, str]]:
    """Extract available options from <select id='statusSelect'>."""
    m = _SELECT_STATUS_RE.search(html or "")
    if not m:
        return []
    out = []
    for value, label in _OPTION_RE.findall(m.group(1)):
        v = value.strip()
        lbl = re.sub(r"<[^>]+>", "", label).strip()
        if v:
            out.append({"value": v, "label": lbl})
    return out


def _redact(payload: Any) -> Any:
    if not isinstance(payload, dict):
        return payload
    secret_keys = {"password", "__requestverificationtoken", "cookie", "authorization"}
    return {
        k: ("<REDACTED>" if k.lower() in secret_keys else v)
        for k, v in payload.items()
    }


class EsebaOfficerError(RuntimeError):
    """Raised when an Officer Portal request fails or returns an unexpected response."""


class EsebaOfficerClient:
    """Cookie-session HTTP client for the e-Seba Officer / Department Portal."""

    def __init__(self, base_url: str | None = None, timeout: int | None = None, session=None, on_log=None):
        self.base_url = (
            base_url
            or current_app.config.get("ESEBA_OFFICER_BASE_URL")
            or current_app.config["ESEBA_BASE_URL"]
        ).rstrip("/")
        self.timeout = timeout or current_app.config.get("ESEBA_OFFICER_TIMEOUT", 20)
        self.session = session or requests.Session()
        self.on_log = on_log

    def _emit_log(self, step: str, method: str, path: str, http_status: int | None, ok: bool,
                  req_payload=None, resp_payload=None):
        if self.on_log:
            try:
                self.on_log(
                    step=step,
                    method=method,
                    endpoint=path,
                    http_status=http_status,
                    ok=ok,
                    request_payload=_redact(req_payload),
                    response_payload=_redact(resp_payload),
                )
            except Exception:
                pass

    def _request(self, method: str, path: str, step: str = "officer_api", **kwargs) -> requests.Response:
        url = f"{self.base_url}{path}"
        kwargs.setdefault("timeout", self.timeout)
        req_payload = kwargs.get("json") if "json" in kwargs else kwargs.get("data")
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            self._emit_log(step, method, path, None, False, req_payload, {"error": str(exc)})
            raise EsebaOfficerError(f"Officer request failed ({method} {path}): {exc}") from exc
        ok = resp.status_code < 400
        self._emit_log(
            step, method, path, resp.status_code, ok, req_payload,
            {"location": resp.headers.get("Location"), "length": len(resp.content or b"")},
        )
        return resp

    def _service_cfg(self, service_code: str) -> dict[str, str]:
        code = service_code.upper()
        if code not in SERVICE_PATHS:
            raise EsebaOfficerError(f"Unsupported officer action service: {service_code} (expected DOM or INC)")
        return SERVICE_PATHS[code]

    # -------- Auth & Landing --------
    def get_login_page(self) -> dict[str, Any]:
        resp = self._request("GET", "/", step="officer_login_page")
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"Login page returned HTTP {resp.status_code}")
        return {"csrf_token": extract_csrf_token(resp.text), "html": resp.text}

    def login(self, username: str, password: str, math_answer: str, csrf_token: str | None = None) -> dict[str, Any]:
        if not csrf_token:
            csrf_token = self.get_login_page()["csrf_token"]
        data = {
            "Username": username,
            "Password": password,
            "MathAnswer": str(math_answer),
            "__Invariant": "MathAnswer",
            "__RequestVerificationToken": csrf_token or "",
        }
        resp = self._request("POST", "/", step="officer_login", data=data, allow_redirects=False)
        location = resp.headers.get("Location", "")
        ok = resp.status_code in (302, 303) and "/Admin/Home" in location
        return {"ok": ok, "status_code": resp.status_code, "location": location}

    def logout(self) -> dict[str, Any]:
        resp = self._request("GET", "/Public/Logout", step="officer_logout", allow_redirects=False)
        return {"ok": resp.status_code in (200, 302, 303), "location": resp.headers.get("Location", "")}

    # -------- Lists & Dropdowns --------
    def list_applications(self, service_code: str, udr_id: int | str = 285, status: str = "Submitted") -> dict[str, Any]:
        code = service_code.upper()
        if code not in LIST_PATHS:
            raise EsebaOfficerError(f"Unsupported list service code: {service_code}")
        params: dict[str, Any] = {"udrId": udr_id, "status": status}
        if code != "PRC":
            params["service"] = code
        resp = self._request("GET", LIST_PATHS[code], step="officer_list", params=params)
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"List applications returned HTTP {resp.status_code}")
        return {"status_code": resp.status_code, "html": resp.text}

    def get_admin_subdivisions(self, district_id: int | str) -> Any:
        resp = self._request("GET", "/Admin/GetSubDivisions", step="officer_subdivisions",
                             params={"districtId": district_id})
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"GetSubDivisions returned HTTP {resp.status_code}")
        return resp.json()

    def get_admin_offices(self, district_id: int | str) -> Any:
        resp = self._request("GET", "/Admin/GetOffices", step="officer_offices",
                             params={"districtId": district_id})
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"GetOffices returned HTTP {resp.status_code}")
        return resp.json()

    # -------- Details & Actions (DOM / INC) --------
    def get_application_details(self, service_code: str, app_submission_id: int | str) -> dict[str, Any]:
        cfg = self._service_cfg(service_code)
        path = cfg["details"].format(id=app_submission_id)
        resp = self._request("GET", path, step="officer_details")
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"Application details returned HTTP {resp.status_code}")
        return {
            "status_code": resp.status_code,
            "csrf_token": extract_csrf_token(resp.text),
            "status_options": extract_status_options(resp.text),
            "html": resp.text,
        }

    def update_status(
        self,
        service_code: str,
        app_submission_id: int | str,
        status: str,
        user_remarks: str = "",
        csrf_token: str | None = None,
        action_file: tuple[str, bytes, str] | None = None,
    ) -> dict[str, Any]:
        code = service_code.upper()
        cfg = self._service_cfg(code)
        allowed = STATUS_OPTIONS_BY_SERVICE[code]
        if status not in allowed:
            raise EsebaOfficerError(f"Invalid status '{status}' for {code}. Allowed: {allowed}")
        if not csrf_token:
            csrf_token = self.get_application_details(code, app_submission_id)["csrf_token"]
        data = {
            "appSubmissionId": str(app_submission_id),
            "status": status,
            "userRemarks": user_remarks,
            "__RequestVerificationToken": csrf_token or "",
        }
        files = {"actionFile": action_file} if action_file else {"actionFile": ("", b"", "application/octet-stream")}
        resp = self._request(
            "POST", cfg["update_status"], step="officer_update_status",
            data=data, files=files, allow_redirects=False,
        )
        location = resp.headers.get("Location", "")
        ok = resp.status_code in (302, 303)
        return {"ok": ok, "status_code": resp.status_code, "location": location}

    def undo_last_action(
        self,
        service_code: str,
        app_submission_id: int | str,
        csrf_token: str | None = None,
    ) -> dict[str, Any]:
        code = service_code.upper()
        cfg = self._service_cfg(code)
        if not csrf_token:
            csrf_token = self.get_application_details(code, app_submission_id)["csrf_token"]
        data = {
            "appSubmissionId": str(app_submission_id),
            "__RequestVerificationToken": csrf_token or "",
        }
        resp = self._request(
            "POST", cfg["undo_status"], step="officer_undo_status",
            data=data, allow_redirects=False,
        )
        return {
            "ok": resp.status_code in (302, 303),
            "status_code": resp.status_code,
            "location": resp.headers.get("Location", ""),
        }

    # -------- Digital Signature (DSC via SignalR) --------
    def negotiate_signer_hub(self) -> dict[str, Any]:
        resp = self._request(
            "POST", "/SignerDigitalHub/negotiate", step="officer_signer_negotiate",
            params={"negotiateVersion": 1},
        )
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"SignerDigitalHub negotiate returned HTTP {resp.status_code}")
        return resp.json()

    def sign_pdf(
        self,
        sel_cert: str,
        sd_hub_connection_id: str,
        cert_thumb_print: str,
        application_nos: list[str],
    ) -> dict[str, Any]:
        payload = {
            "SelCert": sel_cert,
            "SDHubConnectionId": sd_hub_connection_id,
            "CertThumbPrint": cert_thumb_print,
            "ApplicationNos": application_nos,
        }
        resp = self._request(
            "POST", "/Revenue/SignPDF", step="officer_sign_pdf",
            json=payload, headers={"Content-Type": "application/json; charset=utf-8"},
        )
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"SignPDF returned HTTP {resp.status_code}")
        return resp.json()

    # -------- Reports --------
    def get_chart_data(self, chart_type: str = "bar", mode: str = "", department_id: str = "", district_id: str = "") -> Any:
        resp = self._request(
            "GET", "/Report/ChartData", step="officer_chart_data",
            params={
                "chartType": chart_type,
                "mode": mode,
                "departmentId": department_id,
                "districtId": district_id,
            },
        )
        if resp.status_code >= 400:
            raise EsebaOfficerError(f"ChartData returned HTTP {resp.status_code}")
        return resp.json()

