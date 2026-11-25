"""Mock e-Seba pages (registration, document update), officer approval, certificate files and verification.
These stand in for the real portal in the PoC and raise the same events a portal callback would."""
import io

from flask import Blueprint, abort, jsonify, render_template, request, send_file

from .. import bot_config as cfg
from ..extensions import db
from ..models import Application, Certificate, Citizen, ConversationState, Notification
from ..rules import engine
from ..rules.engine import DOC_LABELS
from ..services import certificate as cert_svc
from ..services import events
from .admin import require_key

bp = Blueprint("portal", __name__)


def _from_token(token: str, journey: str):
    n = Notification.query.filter_by(deep_link_token=token, journey_code=journey).first()
    if n is None:
        abort(404)
    return db.session.get(Citizen, n.citizen_id), n.service_code


# ---------------- Journey 2: registration ----------------
@bp.route("/portal/register/<token>", methods=["GET", "POST"])
def register(token):
    c, svc = _from_token(token, "not_registered")
    done = False
    if request.method == "POST":
        events.registration_completed(c.citizen_id, svc)
        done = True
    return render_template("register.html", title="Register on e-Seba", citizen=c, done=done,
                           service_name=cfg.service_name(svc), masked="******" + (c.whatsapp_no or "")[-4:])


# ---------------- Journey 3: documents ----------------
@bp.route("/portal/documents/<token>", methods=["GET", "POST"])
def documents(token):
    c, svc = _from_token(token, "document_missing")
    done = False
    if request.method == "POST":
        uploaded = [d for d, f in request.files.items() if f and f.filename]
        events.document_updated(c.citizen_id, svc, uploaded)
        done = True
    result = engine.evaluate(c, svc)
    return render_template("documents.html", title="Update documents", citizen=c, done=done,
                           service_name=cfg.service_name(svc), missing=result["missing_docs"], labels=DOC_LABELS)


# ---------------- Officer approval (Income) ----------------
def _pending():
    rows = []
    for a in Application.query.filter_by(status="pending_officer_approval").all():
        c = db.session.get(Citizen, a.citizen_id)
        st = db.session.get(ConversationState, c.whatsapp_no) if c.whatsapp_no else None
        declared = (st.context or {}).get("declared_income") if st and \
            (st.context or {}).get("application_no") == a.application_no else None
        rows.append({"application_no": a.application_no, "name": c.name, "service": cfg.service_name(a.service_code),
                     "income": engine.build_facts(c)["family_income"], "declared": declared})
    return rows


def _login_required(fn):
    from .dashboard import login_required
    return login_required(fn)


@bp.get("/officer")
@_login_required
def officer():
    return render_template("officer.html", title="Officer", apps=_pending(), message=request.args.get("msg"))


@bp.post("/officer/approve/<application_no>")
@_login_required
def officer_approve(application_no):
    a = db.session.get(Application, application_no)
    if a is None or a.status != "pending_officer_approval":
        abort(404)
    a.officer_action = "approved"
    db.session.commit()
    cert = cert_svc.issue(application_no)
    return render_template("officer.html", title="Officer", apps=_pending(),
                           message=f"{application_no} approved. Certificate {cert.certificate_no} sent on WhatsApp.")


@bp.post("/api/applications/<application_no>/approve")
@require_key
def api_approve(application_no):
    a = db.session.get(Application, application_no)
    if a is None or a.status != "pending_officer_approval":
        abort(404)
    a.officer_action = "approved"
    db.session.commit()
    cert = cert_svc.issue(application_no)
    return jsonify(application_no=application_no, certificate_no=cert.certificate_no)


# ---------------- Events API (what the real portal would call) ----------------
@bp.post("/api/events/registration-completed")
@require_key
def api_registration_completed():
    d = request.get_json(force=True)
    return jsonify(events.registration_completed(d["citizen_id"], d.get("service_code", "PRC")))


@bp.post("/api/events/document-updated")
@require_key
def api_document_updated():
    d = request.get_json(force=True)
    return jsonify(events.document_updated(d["citizen_id"], d.get("service_code", "PRC"), d["doc_types"]))


# ---------------- Certificate files and verification ----------------
@bp.get("/files/<token>.pdf")
def files(token):
    cert = Certificate.query.filter_by(file_token=token).first()
    if cert is None or not cert.pdf_data:
        abort(404)
    # ?download=1 saves the file; without it the PDF opens in the browser
    return send_file(io.BytesIO(cert.pdf_data), mimetype="application/pdf",
                     as_attachment=request.args.get("download") == "1",
                     download_name=f"{cert.certificate_no.replace('/', '_')}.pdf")


@bp.get("/verify/<qr_token>")
def verify(qr_token):
    cert = Certificate.query.filter_by(qr_token=qr_token).first()
    citizen, svc_name = None, None
    if cert:
        app = db.session.get(Application, cert.application_no)
        citizen = db.session.get(Citizen, app.citizen_id)
        svc_name = cfg.service_name(app.service_code)
    return render_template("verify.html", title="Verify certificate", cert=cert, citizen=citizen,
                           service_name=svc_name)
