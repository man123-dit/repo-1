"""Tables of the Citizen Services module. Prefix assist_ keeps them apart from the proactive PoC."""
from datetime import datetime

from ..extensions import db


def now():
    return datetime.utcnow()


class AssistConversation(db.Model):
    __tablename__ = "assist_conversation"
    wa_id = db.Column(db.String(20), primary_key=True)
    state = db.Column(db.String(40), default="START")
    context = db.Column(db.JSON, default=dict)
    updated_at = db.Column(db.DateTime, default=now, onupdate=now)


class AssistMessage(db.Model):
    """Chat log shown on the Citizen Services phone. direction: in (citizen) / out (bot)."""
    __tablename__ = "assist_message"
    id = db.Column(db.Integer, primary_key=True)
    wa_id = db.Column(db.String(20), index=True)
    direction = db.Column(db.String(3))
    kind = db.Column(db.String(20))          # text, buttons, list, form, document
    payload = db.Column(db.JSON)
    created_at = db.Column(db.DateTime, default=now)


class AssistApplication(db.Model):
    __tablename__ = "assist_application"
    application_no = db.Column(db.String(30), primary_key=True)
    citizen_id = db.Column(db.String(40), index=True)        # manipur_citizen_id
    wa_id = db.Column(db.String(20))
    service_code = db.Column(db.String(10))                  # DOM, PRC, INC
    status = db.Column(db.String(20), default="draft")       # draft, under_review, returned, issued, rejected
    form = db.Column(db.JSON, default=dict)
    office = db.Column(db.String(80))
    officer_remark = db.Column(db.Text)
    returned_docs = db.Column(db.JSON, default=list)
    returned_fields = db.Column(db.JSON, default=list)
    submissions = db.Column(db.Integer, default=0)
    es_app_submission_id = db.Column(db.BigInteger)
    ack_token = db.Column(db.String(40))
    ack_pdf = db.Column(db.LargeBinary)
    certificate_no = db.Column(db.String(40))
    cert_token = db.Column(db.String(40))
    cert_pdf = db.Column(db.LargeBinary)
    created_at = db.Column(db.DateTime, default=now)
    submitted_at = db.Column(db.DateTime)
    decided_at = db.Column(db.DateTime)


class AssistDocument(db.Model):
    """A document uploaded in the chat for an application."""
    __tablename__ = "assist_document"
    id = db.Column(db.Integer, primary_key=True)
    application_no = db.Column(db.String(30), db.ForeignKey("assist_application.application_no"), index=True)
    doc_type = db.Column(db.String(30))
    file_name = db.Column(db.String(200))
    mimetype = db.Column(db.String(80))
    data = db.Column(db.LargeBinary)
    token = db.Column(db.String(40), unique=True)
    uploaded_at = db.Column(db.DateTime, default=now)


class AssistEvent(db.Model):
    """History of an application, shown to the officer."""
    __tablename__ = "assist_event"
    id = db.Column(db.Integer, primary_key=True)
    application_no = db.Column(db.String(30), index=True)
    event = db.Column(db.String(40))
    actor = db.Column(db.String(40))
    note = db.Column(db.Text)
    at = db.Column(db.DateTime, default=now)


class EsebaApiLog(db.Model):
    """Persists every e-Seba API request/response (SQLite locally, PostgreSQL on staging)."""
    __tablename__ = "eseba_api_logs"
    id = db.Column(db.Integer, primary_key=True)
    application_no = db.Column(db.String(30), index=True)
    service_code = db.Column(db.String(10))
    step = db.Column(db.String(40), index=True)         # otp, regis, address, details, attachment, submit, status
    method = db.Column(db.String(10))
    endpoint = db.Column(db.String(200))
    http_status = db.Column(db.Integer)
    ok = db.Column(db.Boolean, default=False)
    request_payload = db.Column(db.JSON)
    response_payload = db.Column(db.JSON)
    created_at = db.Column(db.DateTime, default=now)
