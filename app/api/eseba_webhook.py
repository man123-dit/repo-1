"""Inbound status notification webhook from e-Seba Manipur.

POST /api/webhooks/eseba-status
Headers:
  Content-Type: application/json
  X-Eseba-Api-Key: <ESEBA_WEBHOOK_SECRET>
"""
import base64
import hmac
import secrets

from flask import Blueprint, current_app, jsonify, request

from ..assist import bot, catalog
from ..assist.models import AssistApplication, AssistEvent, EsebaApiLog
from ..extensions import db
from ..services import ws_sync

bp = Blueprint("eseba_webhook", __name__)


def _find_application(application_no: str, app_submission_id=None) -> AssistApplication | None:
    app = db.session.get(AssistApplication, application_no)
    if app:
        return app
    if app_submission_id is not None:
        try:
            app = AssistApplication.query.filter_by(es_app_submission_id=int(app_submission_id)).first()
            if app:
                return app
        except (TypeError, ValueError):
            pass
    # Match against staging ApplicationNo stored in form JSON
    candidates = AssistApplication.query.filter(AssistApplication.status != "draft").order_by(
        AssistApplication.created_at.desc()
    ).all()
    for row in candidates:
        if (row.form or {}).get("eseba_application_no") == application_no:
            return row
    return None


@bp.post("/api/webhooks/eseba-status")
def eseba_status_webhook():
    secret = current_app.config.get("ESEBA_WEBHOOK_SECRET", "")
    if secret:
        provided = (request.headers.get("X-Eseba-Api-Key") or "").strip()
        if not provided or not hmac.compare_digest(provided, secret):
            return jsonify({"status": False, "msg": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    application_no = str(body.get("applicationNo") or "").strip()
    new_status = str(body.get("status") or "").strip()
    if not application_no or not new_status:
        return jsonify({"status": False, "msg": "applicationNo and status are required"}), 400

    app = _find_application(application_no, body.get("appSubmissionId"))
    if not app:
        return jsonify({"status": False, "msg": "Application not found"}), 404

    remarks = body.get("remarks")
    office_name = body.get("officeName") or app.office
    cert_url = body.get("certificateUrl")
    cert_b64 = body.get("certificateBase64")
    cert_filename = (body.get("certificateFileName") or f"{application_no.replace('/', '_')}.pdf").strip()
    decoded_pdf = None
    if cert_b64 and isinstance(cert_b64, str):
        try:
            raw_b64 = cert_b64.split(",", 1)[1] if "," in cert_b64[:80] else cert_b64
            decoded_pdf = base64.b64decode(raw_b64.strip())
        except Exception:
            current_app.logger.warning("Invalid certificateBase64 for %s", application_no, exc_info=True)
            decoded_pdf = None

    form = dict(app.form or {})
    form["eseba_status"] = new_status
    if office_name:
        form["eseba_office_name"] = office_name
    if remarks:
        form["eseba_remarks"] = remarks
    if cert_url:
        form["eseba_certificate_url"] = cert_url
    if body.get("mobileNo"):
        form["eseba_mobile_no"] = str(body["mobileNo"])
    if body.get("manipurCitizenId"):
        form["eseba_citizen_id"] = str(body["manipurCitizenId"]).strip()
    if decoded_pdf:
        app.cert_pdf = decoded_pdf
        app.cert_token = app.cert_token or secrets.token_urlsafe(16)
        app.certificate_no = app.certificate_no or cert_filename.rsplit(".", 1)[0] or application_no
        form["eseba_certificate_filename"] = cert_filename
    app.form = form

    low = new_status.lower()
    if "return" in low:
        app.status = "returned"
        app.officer_remark = remarks or "Returned for correction."
    elif "reject" in low:
        app.status = "rejected"
        app.officer_remark = remarks or "Application rejected."
    elif "approv" in low or "issue" in low:
        app.status = "issued"
        if remarks:
            app.officer_remark = remarks

    db.session.add(AssistEvent(
        application_no=app.application_no,
        event="eseba_webhook_status",
        actor="eseba",
        note=f"{new_status}" + (f" | {remarks}" if remarks else ""),
    ))
    safe_log_payload = dict(body)
    if cert_b64 and isinstance(cert_b64, str):
        safe_log_payload["certificateBase64"] = f"<BASE64 len={len(cert_b64)}>"
        safe_log_payload["certificateDecodedBytes"] = len(decoded_pdf) if decoded_pdf else 0
    db.session.add(EsebaApiLog(
        application_no=app.application_no,
        service_code=app.service_code,
        step="webhook",
        method="POST",
        endpoint="/api/webhooks/eseba-status",
        http_status=200,
        ok=True,
        request_payload=safe_log_payload,
        response_payload={"status": True, "msg": "Notification received", "applicationNo": application_no},
    ))
    db.session.commit()
    ws_sync.sync_application_status(
        app,
        event_status=new_status,
        actor_type="DEPARTMENT",
        source="ESEBA_WEBHOOK",
        remarks=remarks or None,
        certificate_uri=cert_url or None,
    )
    ws_sync.sync_api_log(
        application_no=application_no,
        service_code=app.service_code,
        step="webhook",
        method="POST",
        endpoint="/api/webhooks/eseba-status",
        http_status=200,
        ok=True,
        request_payload=safe_log_payload,
        response_payload={"status": True, "msg": "Notification received", "applicationNo": application_no},
        wa_id=app.wa_id,
    )

    # Push live notification straight into the citizen's WhatsApp chat
    svc_title = catalog.ALL_SERVICES.get(app.service_code, {}).get("title", app.service_code)
    msg = f"*Application Update*\n\nApplication *{application_no}* ({svc_title})\nStatus: *{new_status}*"
    if office_name:
        msg += f"\nOffice: {office_name}"
    if remarks:
        msg += f"\nRemarks: {remarks}"
    if cert_url and not decoded_pdf:
        msg += f"\nCertificate: {cert_url}"
    try:
        if decoded_pdf and app.cert_token:
            bot.post(
                app.wa_id,
                "document",
                link=f"/assist/files/cert/{app.cert_token}.pdf",
                filename=cert_filename,
                text=msg,
            )
        else:
            bot.text(app.wa_id, msg)
    except Exception:
        current_app.logger.warning("Failed to push webhook notification to chat", exc_info=True)

    return jsonify({"status": True, "msg": "Notification received", "applicationNo": application_no}), 200

