"""Consent evidence and application creation."""
from datetime import datetime

from ..extensions import db
from ..models import Application, Consent


def record(citizen_id: str, service_code: str, declaration: str, decision: str,
           otp_verified: bool, channel: str = "whatsapp") -> Consent:
    c = Consent(citizen_id=citizen_id, service_code=service_code, declaration_text=declaration,
                decision=decision, otp_verified=otp_verified, channel=channel)
    db.session.add(c)
    db.session.flush()
    c.reference_no = f"REF{datetime.utcnow():%Y%m%d}{c.consent_id:05d}"
    db.session.commit()
    return c


def create_application(citizen_id: str, service_code: str, status: str) -> Application:
    count = Application.query.count() + 1
    app_no = f"{service_code}-{datetime.utcnow():%Y}-{count:05d}"
    a = Application(application_no=app_no, citizen_id=citizen_id, service_code=service_code, status=status)
    db.session.add(a)
    db.session.commit()
    return a
