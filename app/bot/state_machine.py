"""Journey state machine. Texts and buttons come from bot_config/journeys.yaml.

Journey 1 (eligible):   NOTIFIED -> DECLARATION -> OTP_SENT -> AWAITING_ISSUE (PRC)
                                                         \\-> INCOME_CONFIRM -> PENDING_APPROVAL (INC)
Journey 2 (not registered): AWAIT_REGISTRATION   (link sent; continues on registration event)
Journey 3 (document missing): AWAIT_DOCUMENTS    (link sent; continues on document-update event)
"""
import secrets
from datetime import datetime

from .. import bot_config as cfg
from ..extensions import db
from ..models import Citizen, ConversationState, Notification
from ..rules.engine import DOC_LABELS
from ..services import consent as consent_svc
from ..services import otp as otp_svc
from .messaging import provider_id, send

JOURNEY_STATES = {"NOTIFIED", "DECLARATION", "OTP_SENT", "INCOME_CONFIRM", "INCOME_UPDATE"}


def _state(c: Citizen) -> ConversationState:
    st = db.session.get(ConversationState, c.whatsapp_no)
    if st is None:
        st = ConversationState(whatsapp_no=c.whatsapp_no, citizen_id=c.citizen_id, context={})
        db.session.add(st)
    return st


def _set(st: ConversationState, state: str, **ctx):
    st.state = state
    st.context = {**(st.context or {}), **ctx}
    db.session.commit()


def _masked(wa_id: str) -> str:
    return "******" + wa_id[-4:]


# ---------------- Starting a journey (proactive notification) ----------------
def start_journey(c: Citizen, service_code: str, outcome: str, missing_docs: list | None = None) -> dict:
    """Send the first message of the journey that matches the outcome. Returns a short status."""
    if not c.whatsapp_no:
        return {"citizen_id": c.citizen_id, "status": "skipped_no_whatsapp"}
    if c.opted_out:
        return {"citizen_id": c.citizen_id, "status": "skipped_opted_out"}
    if outcome == "not_eligible":
        return {"citizen_id": c.citizen_id, "status": "skipped_not_eligible"}

    svc_name = cfg.service_name(service_code)
    st = _state(c)
    token = None

    if outcome == "eligible":
        result = send(c.whatsapp_no, "buttons",
                      body=cfg.text("journeys.eligible.notice", name=c.name, service_name=svc_name),
                      buttons=cfg.buttons("journeys.eligible.notice"))
        st.journey_code, st.service_code = "eligible", service_code
        _set(st, "NOTIFIED", service_code=service_code)
    elif outcome == "not_registered":
        token = secrets.token_urlsafe(12)
        link = f"{cfg.setting('portal_base_url')}/register/{token}"
        result = send(c.whatsapp_no, "text", text=cfg.text("journeys.not_registered.notice",
                                                            name=c.name, service_name=svc_name, link=link))
        st.journey_code, st.service_code = "not_registered", service_code
        _set(st, "AWAIT_REGISTRATION", service_code=service_code, token=token)
    elif outcome == "document_missing":
        token = secrets.token_urlsafe(12)
        link = f"{cfg.setting('portal_base_url')}/documents/{token}"
        docs = ", ".join(DOC_LABELS.get(d, d) for d in (missing_docs or []))
        result = send(c.whatsapp_no, "text", text=cfg.text("journeys.document_missing.notice", name=c.name,
                                                            service_name=svc_name, missing_docs=docs, link=link))
        st.journey_code, st.service_code = "document_missing", service_code
        _set(st, "AWAIT_DOCUMENTS", service_code=service_code, token=token, missing_docs=missing_docs or [])
    else:
        return {"citizen_id": c.citizen_id, "status": f"unknown_outcome_{outcome}"}

    db.session.add(Notification(citizen_id=c.citizen_id, service_code=service_code, journey_code=outcome,
                                channel="whatsapp", deep_link_token=token,
                                provider_msg_id=provider_id(result), status="sent"))
    db.session.commit()
    return {"citizen_id": c.citizen_id, "status": "sent", "journey": outcome}


# ---------------- Handling replies inside a journey ----------------
def handle(st: ConversationState, c: Citizen, text: str, button_id: str | None) -> bool:
    """Returns True if the message belonged to an active journey step."""
    if st.state not in JOURNEY_STATES:
        return False
    svc = (st.context or {}).get("service_code") or st.service_code
    svc_name = cfg.service_name(svc)
    wa = c.whatsapp_no
    declaration = cfg.config()["services"][svc]["declaration"]
    declaration = " ".join(declaration.split()).format(name=c.name)

    if st.state == "NOTIFIED":
        if button_id == "J1_YES":
            send(wa, "buttons", body=declaration, buttons=cfg.buttons("journeys.eligible.declaration"))
            _set(st, "DECLARATION")
        elif button_id == "J1_NO":
            consent_svc.record(c.citizen_id, svc, declaration, "declined", False)
            send(wa, "text", text=cfg.text("journeys.eligible.declined"))
            _set(st, "CLOSED")
        else:
            send(wa, "text", text=cfg.text("common.unexpected"))
        return True

    if st.state == "DECLARATION":
        if button_id == "J1_AGREE":
            code = otp_svc.create(c.citizen_id)
            # PoC: OTP goes on WhatsApp. Production: SMS or an approved authentication template.
            send(wa, "text", text=cfg.text("journeys.eligible.otp_message", otp=code))
            send(wa, "text", text=cfg.text("journeys.eligible.otp_sent", masked_mobile=_masked(wa),
                                           otp_ttl=cfg.setting("otp_ttl_minutes")))
            _set(st, "OTP_SENT")
        elif button_id == "J1_DISAGREE":
            consent_svc.record(c.citizen_id, svc, declaration, "declined", False)
            send(wa, "text", text=cfg.text("journeys.eligible.declined"))
            _set(st, "CLOSED")
        else:
            send(wa, "text", text=cfg.text("common.unexpected"))
        return True

    if st.state == "OTP_SENT":
        word = (text or "").strip()
        if word.lower() == "resend":
            code = otp_svc.create(c.citizen_id)
            send(wa, "text", text=cfg.text("journeys.eligible.otp_message", otp=code))
            return True
        result, left = otp_svc.verify(c.citizen_id, word)
        if result == "ok":
            con = consent_svc.record(c.citizen_id, svc, declaration, "agreed", True)
            send(wa, "text", text=cfg.text("journeys.eligible.verified", reference_no=con.reference_no))
            if svc == "INC":
                facts_income = _family_income(c)
                send(wa, "buttons", body=cfg.text("journeys.eligible.income_confirm", income=f"{facts_income:,}"),
                     buttons=cfg.buttons("journeys.eligible.income_confirm"))
                _set(st, "INCOME_CONFIRM", reference_no=con.reference_no)
            else:
                app = consent_svc.create_application(c.citizen_id, svc, status="approved_pending_issue")
                send(wa, "text", text=cfg.text("journeys.eligible.prc_next", service_name=svc_name))
                _set(st, "AWAITING_ISSUE", reference_no=con.reference_no, application_no=app.application_no)
                from ..services import certificate
                certificate.issue(app.application_no)   # PRC: issued at once, no officer step
        elif result == "invalid":
            send(wa, "text", text=cfg.text("journeys.eligible.otp_invalid", left=left))
        elif result == "expired":
            send(wa, "text", text=cfg.text("journeys.eligible.otp_expired"))
        else:  # locked or none
            send(wa, "text", text=cfg.text("journeys.eligible.otp_locked"))
            _set(st, "CLOSED")
        return True

    if st.state == "INCOME_CONFIRM":
        if button_id == "J1_INC_CONFIRM":
            _income_done(st, c, svc, declared=None)
        elif button_id == "J1_INC_UPDATE":
            send(wa, "text", text=cfg.text("journeys.eligible.income_ask"))
            _set(st, "INCOME_UPDATE")
        else:
            send(wa, "text", text=cfg.text("common.unexpected"))
        return True

    if st.state == "INCOME_UPDATE":
        digits = (text or "").replace(",", "").strip()
        if digits.isdigit():
            _income_done(st, c, svc, declared=int(digits))
        else:
            send(wa, "text", text=cfg.text("journeys.eligible.income_invalid"))
        return True

    return False


def _family_income(c: Citizen) -> int:
    from ..rules.engine import build_facts
    return build_facts(c)["family_income"]


def _income_done(st, c, svc, declared):
    app = consent_svc.create_application(c.citizen_id, svc, status="pending_officer_approval")
    send(c.whatsapp_no, "text", text=cfg.text("journeys.eligible.inc_next", application_no=app.application_no))
    _set(st, "PENDING_APPROVAL", application_no=app.application_no, declared_income=declared,
         completed_at=datetime.utcnow().isoformat())
