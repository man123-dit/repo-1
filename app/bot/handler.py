"""Bot entry point for every incoming message: keywords first, then the active journey, then the menu."""
import logging
from datetime import datetime

from .. import bot_config as cfg
from ..extensions import db
from ..models import Application, Citizen, ConversationState
from ..rules import engine
from . import state_machine
from .messaging import send

log = logging.getLogger("bot")

STATUS_LABELS = {
    "approved_pending_issue": "approved, certificate being generated",
    "pending_officer_approval": "with the officer for verification",
    "issued": "certificate issued",
}


def handle_inbound(wa_id: str, text: str, button_id: str | None):
    st = db.session.get(ConversationState, wa_id)
    citizen = Citizen.query.filter_by(whatsapp_no=wa_id).first()
    if st is None:
        st = ConversationState(whatsapp_no=wa_id, citizen_id=citizen.citizen_id if citizen else None,
                               state="IDLE", context={})
        db.session.add(st)
    st.last_inbound_at = datetime.utcnow()
    db.session.commit()

    if not citizen:
        send(wa_id, "text", text=cfg.text("common.not_linked"))
        return

    word = (text or "").strip().lower()

    # 1. Keywords that work in any state
    if word == "stop":
        citizen.opted_out = True
        st.state = "CLOSED"
        db.session.commit()
        send(wa_id, "text", text=cfg.text("common.opted_out"))
        return
    if word in ("hi", "hello", "menu") and not button_id:
        citizen.opted_out = False
        st.state = "IDLE"
        db.session.commit()
        _menu(citizen)
        return
    if word == "status" or button_id == "MENU_STATUS":
        _status(citizen)
        return
    if word == "help" or button_id == "MENU_HELP":
        send(wa_id, "text", text=cfg.text("common.help"))
        return

    # 2. Active journey step (Yes/No, Agree/Disagree, OTP, income)
    if state_machine.handle(st, citizen, text, button_id):
        return

    # 3. Menu actions
    if button_id == "MENU_ELIGIBILITY":
        _check_eligibility(citizen)
        return

    send(wa_id, "text", text=cfg.text("common.unexpected"))


def _menu(c: Citizen):
    send(c.whatsapp_no, "buttons", body=cfg.text("common.menu", name=c.name), buttons=cfg.buttons("common.menu"))


def _status(c: Citizen):
    apps = Application.query.filter_by(citizen_id=c.citizen_id).order_by(Application.created_at.desc()).all()
    if not apps:
        send(c.whatsapp_no, "text", text=cfg.text("common.no_applications"))
        return
    for a in apps[:3]:
        send(c.whatsapp_no, "text", text=cfg.text("common.status", application_no=a.application_no,
                                                  service_name=cfg.service_name(a.service_code),
                                                  status=STATUS_LABELS.get(a.status, a.status)))


def _check_eligibility(c: Citizen):
    """Citizen-initiated check: run the rules for this citizen and start the best journey."""
    engine.run(["PRC", "INC"], citizen_ids=[c.citizen_id], trigger="citizen")
    priority = {"eligible": 0, "not_registered": 1, "document_missing": 2}
    best = None
    for svc in ("PRC", "INC"):
        r = engine.latest_result(c.citizen_id, svc)
        if r and r.outcome in priority and (best is None or priority[r.outcome] < priority[best.outcome]):
            best = r
    if best is None:
        send(c.whatsapp_no, "text", text=cfg.text("common.nothing_eligible", name=c.name))
        return
    state_machine.start_journey(c, best.service_code, best.outcome, best.missing_docs)
