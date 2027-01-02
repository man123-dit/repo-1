"""Citizen Services pages: the chat (/assist), the form API, files and the officer queue (/assist/officer)."""
import io
import uuid

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for

from ..api.dashboard import login_required
from ..eseba_models import EsCitizen
from ..extensions import db
from ..models import MessageLog
from ..services import ws_sync
from . import applications as apps
from . import bot, catalog
from .models import AssistApplication, AssistConversation, AssistDocument, AssistEvent, AssistMessage

bp = Blueprint("assist", __name__)

PERSONAS = {
    "DEMO1": "Registered · apply for PRC",
    "DEMO2": "Registered · apply for Income Certificate",
    "DEMO3": "Not registered · register on WhatsApp, then apply",
    "DEMO4": "Registered · Jamabandi missing, upload in the form",
    "DEMO5": "Registered · any service",
}


def _personas():
    if current_app.config.get("ESEBA_API_ENABLED"):
        from ..config import Config
        accounts = Config.eseba_test_accounts()
        if accounts:
            out = []
            slots = ["DEMO1", "DEMO2", "DEMO3", "DEMO4", "DEMO5"]
            for i, (username, _pw) in enumerate(accounts[:len(slots)]):
                slot_id = slots[i]
                es = EsCitizen.query.filter_by(manipur_citizen_id=slot_id).first()
                if not es:
                    continue
                real_name = username
                try:
                    pl = apps._live_preload("DOM", citizen_id=slot_id)
                    if pl and (pl.get("personalDetail") or {}).get("applicantName"):
                        real_name = pl["personalDetail"]["applicantName"]
                except Exception:
                    pass
                out.append({
                    "id": username,
                    "name": real_name,
                    "wa": "91" + es.mobile_number,
                    "label": "Staging citizen · Domicile & Income (live e-Seba API)",
                    "registered": True,
                    "aadhaar": apps.demo_aadhaar(es),
                })
            if out:
                return out
    out = []
    for cid, label in PERSONAS.items():
        es = EsCitizen.query.filter_by(manipur_citizen_id=cid).first()
        if es:
            out.append({"id": cid, "name": es.full_name, "wa": "91" + es.mobile_number, "label": label,
                        "registered": apps.is_registered(es), "aadhaar": apps.demo_aadhaar(es)})
    return out


# ---------------- chat ----------------
@bp.get("/assist")
@login_required
def page():
    return render_template("assist.html", personas=_personas(), portal=catalog.PORTAL_URL)


@bp.get("/assist/personas")
@login_required
def personas():
    return jsonify(_personas())


@bp.get("/assist/messages")
@login_required
def messages():
    wa, after = request.args.get("wa", ""), int(request.args.get("after", 0) or 0)
    rows = (AssistMessage.query.filter(AssistMessage.wa_id == wa, AssistMessage.id > after)
            .order_by(AssistMessage.id).limit(200).all())
    return jsonify([{"id": m.id, "dir": m.direction, "kind": m.kind, "at": m.created_at.strftime("%H:%M"),
                     **(m.payload or {})} for m in rows])


@bp.post("/assist/send")
@login_required
def send():
    d = request.get_json(force=True)
    wa, body, button_id = d.get("wa", ""), (d.get("text") or "").strip(), d.get("button_id")
    if not wa or not (body or button_id):
        return jsonify({"ok": False}), 400
    db.session.add(AssistMessage(wa_id=wa, direction="in", kind="text", payload={"text": body}))
    # Shared message log: the admin dashboard lists it under "Recent messages", same as the proactive chat.
    in_msg_id = f"assistin.{uuid.uuid4().hex[:12]}"
    db.session.add(MessageLog(direction="in", whatsapp_no=wa, provider_msg_id=in_msg_id,
                              event_type="assist_button" if button_id else "assist_text",
                              payload={"source": "simulator", "text": body, "button_id": button_id, "assist": True}))
    db.session.commit()
    ws_sync.sync_message(wa, "in", "button" if button_id else "text",
                         {"text": body, "button_id": button_id}, in_msg_id)
    bot.handle(wa, body, button_id)
    return jsonify({"ok": True})


@bp.post("/assist/reset")
@login_required
def reset_chat():
    wa = request.get_json(force=True).get("wa", "")
    AssistMessage.query.filter_by(wa_id=wa).delete()
    AssistConversation.query.filter_by(wa_id=wa).delete()
    db.session.commit()
    return jsonify({"ok": True})


# ---------------- form ----------------
def _app_or_404(app_no) -> AssistApplication:
    app = db.session.get(AssistApplication, app_no)
    if not app:
        abort(404)
    return app


@bp.get("/assist/form/<path:app_no>")
@login_required
def form(app_no):
    return jsonify(apps.form_view(_app_or_404(app_no)))


@bp.post("/assist/form/<path:app_no>/upload")
@login_required
def upload(app_no):
    app = _app_or_404(app_no)
    doc_type, f = request.form.get("doc_type"), request.files.get("file")
    if app.status not in ("draft", "returned") or doc_type not in catalog.DOC_LABELS or not f:
        return jsonify({"ok": False, "msg": "Upload not allowed"}), 400
    apps.save_upload(app, doc_type, f)
    return jsonify({"ok": True, "form": apps.form_view(app)})


@bp.post("/assist/form/<path:app_no>/submit")
@login_required
def submit(app_no):
    app = _app_or_404(app_no)
    d = request.get_json(force=True)
    ok, msg = apps.submit(app, d.get("values") or {}, bool(d.get("declared")))
    if ok:
        bot.after_submit(app, msg)
    return jsonify({"ok": ok, "msg": msg, "form": apps.form_view(app)})


# ---------------- files ----------------
def _pdf(data, name):
    return send_file(io.BytesIO(data), mimetype="application/pdf", download_name=name,
                     as_attachment=request.args.get("download") == "1")


@bp.get("/assist/files/ack/<token>.pdf")
def ack_file(token):
    app = AssistApplication.query.filter_by(ack_token=token).first_or_404()
    return _pdf(app.ack_pdf, f"Acknowledgement_{app.application_no.replace('/', '_')}.pdf")


@bp.get("/assist/files/cert/<token>.pdf")
def cert_file(token):
    app = AssistApplication.query.filter_by(cert_token=token).first_or_404()
    return _pdf(app.cert_pdf, f"{(app.certificate_no or app.application_no).replace('/', '_')}.pdf")


@bp.get("/assist/docs/<token>")
@login_required
def doc_file(token):
    d = AssistDocument.query.filter_by(token=token).first_or_404()
    return send_file(io.BytesIO(d.data), mimetype=d.mimetype or "application/octet-stream", download_name=d.file_name)


@bp.get("/assist/verify/<token>")
def verify(token):
    app = AssistApplication.query.filter_by(cert_token=token).first_or_404()
    es = EsCitizen.query.filter_by(manipur_citizen_id=app.citizen_id).first()
    when = app.decided_at.strftime("%d-%m-%Y") if app.decided_at else ""
    return (f"<html><body style='font-family:Arial;max-width:560px;margin:40px auto'>"
            f"<h2>Certificate verification (PoC)</h2><p>Certificate <b>{app.certificate_no}</b> – "
            f"{catalog.ALL_SERVICES[app.service_code]['title']}</p><p>Issued to <b>{(app.form or {}).get('name') or (es.full_name if es else '')}</b> "
            f"on {when}, application {app.application_no}.</p><p style='color:#666'>Specimen generated from "
            f"synthetic data by the e-Seba proof of concept.</p></body></html>")


# ---------------- officer ----------------
@bp.get("/assist/officer")
@login_required
def officer():
    status = request.args.get("status", "under_review")
    q = AssistApplication.query.filter(AssistApplication.status != "draft")
    if status != "all":
        q = q.filter_by(status=status)
    rows = q.order_by(AssistApplication.submitted_at.desc()).all()
    counts = {s: AssistApplication.query.filter_by(status=s).count()
              for s in ("under_review", "returned", "issued", "rejected")}
    names = {e.manipur_citizen_id: e.full_name for e in EsCitizen.query.filter(
        EsCitizen.manipur_citizen_id.in_([r.citizen_id for r in rows]))} if rows else {}
    return render_template("assist_officer.html", rows=rows, counts=counts, status=status, names=names,
                           labels=apps.STATUS_LABELS, services=catalog.ALL_SERVICES, msg=request.args.get("msg"))


@bp.get("/assist/officer/app/<path:app_no>")
@login_required
def officer_detail(app_no):
    app = _app_or_404(app_no)
    view = apps.form_view(app)
    events = AssistEvent.query.filter_by(application_no=app_no).order_by(AssistEvent.at).all()
    return render_template("assist_officer_detail.html", app=app, view=view, events=events,
                           labels=apps.STATUS_LABELS, doc_labels=catalog.DOC_LABELS)


@bp.post("/assist/officer/app/<path:app_no>")
@login_required
def officer_action(app_no):
    app = _app_or_404(app_no)
    if app.status != "under_review":
        return redirect(url_for("assist.officer_detail", app_no=app_no))
    action, remark = request.form.get("action"), (request.form.get("remark") or "").strip()
    if action == "approve":
        cert_no = apps.officer_approve(app, remark)
        bot.notify_issued(app)
        msg = f"{app_no} approved. Certificate {cert_no} sent on WhatsApp."
    elif action == "return":
        docs, fields = request.form.getlist("docs"), request.form.getlist("fields")
        if not remark:
            return redirect(url_for("assist.officer_detail", app_no=app_no))
        apps.officer_return(app, docs, fields, remark)
        bot.notify_returned(app)
        msg = f"{app_no} returned to the citizen for correction."
    elif action == "reject":
        if not remark:
            return redirect(url_for("assist.officer_detail", app_no=app_no))
        apps.officer_reject(app, remark)
        bot.notify_rejected(app)
        msg = f"{app_no} rejected. The citizen has been informed on WhatsApp."
    else:
        abort(400)
    return redirect(url_for("assist.officer", status="under_review", msg=msg))
