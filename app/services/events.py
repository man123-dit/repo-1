"""Events from the e-Seba portal (layer 2). Each event updates the source data, re-runs the rule
engine for that citizen, and starts the journey that now applies (layer 3 -> layer 4)."""
from datetime import datetime

from .. import bot_config as cfg
from ..bot.messaging import send
from ..extensions import db
from ..ingestion import eseba_sync
from ..models import Citizen, CitizenDocument, EsebaRegistration
from ..rules import engine
from ..rules.engine import DOC_LABELS


def _reevaluate_and_notify(c: Citizen, service_code: str, trigger: str) -> dict:
    from ..bot.state_machine import start_journey

    engine.run([service_code], citizen_ids=[c.citizen_id], trigger=trigger)
    r = engine.latest_result(c.citizen_id, service_code)
    if r.outcome == "document_missing" and trigger == "document_updated" and c.whatsapp_no:
        # Some documents are still missing: say which, keep the same journey
        from ..bot import state_machine
        st = state_machine._state(c)
        link = f"{cfg.setting('portal_base_url')}/documents/{(st.context or {}).get('token', '')}"
        send(c.whatsapp_no, "text", text=cfg.text("journeys.eligible.still_missing",
                                                  service_name=cfg.service_name(service_code),
                                                  missing_docs=", ".join(DOC_LABELS.get(d, d) for d in r.missing_docs),
                                                  link=link))
        return {"outcome": r.outcome, "status": "still_missing"}
    return {"outcome": r.outcome, **start_journey(c, service_code, r.outcome, r.missing_docs)}


def registration_completed(citizen_id: str, service_code: str) -> dict:
    c = db.session.get(Citizen, citizen_id)
    if not db.session.get(EsebaRegistration, citizen_id):
        db.session.add(EsebaRegistration(citizen_id=citizen_id, eseba_user_id=f"ESB-{citizen_id}"))
        db.session.commit()
    eseba_sync.mark_registered(citizen_id)          # keep the e-Seba citizen table current
    if c.whatsapp_no:
        send(c.whatsapp_no, "text", text=cfg.text("journeys.eligible.registered", name=c.name))
    return _reevaluate_and_notify(c, service_code, "registration_completed")


def document_updated(citizen_id: str, service_code: str, doc_types: list[str]) -> dict:
    c = db.session.get(Citizen, citizen_id)
    for d in doc_types:
        doc = CitizenDocument.query.filter_by(citizen_id=citizen_id, doc_type=d).first()
        if doc is None:
            doc = CitizenDocument(citizen_id=citizen_id, doc_type=d)
            db.session.add(doc)
        doc.status, doc.updated_at = "available", datetime.utcnow()
    db.session.commit()
    eseba_sync.add_documents(citizen_id, doc_types)  # keep the e-Seba attachment table current
    if c.whatsapp_no:
        send(c.whatsapp_no, "text", text=cfg.text("journeys.eligible.documents_received", name=c.name))
    return _reevaluate_and_notify(c, service_code, "document_updated")
