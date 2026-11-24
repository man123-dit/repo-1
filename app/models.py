"""Database tables (20), grouped by architecture layer."""
from datetime import datetime

from .extensions import db


def now():
    return datetime.utcnow()


# ---------------- Layer 1: Sources ----------------
class SourceRegistry(db.Model):
    __tablename__ = "source_registry"
    source_id = db.Column(db.String(40), primary_key=True)
    service_code = db.Column(db.String(10))           # PRC, INC or ALL
    source_name = db.Column(db.String(120))
    source_type = db.Column(db.String(20))            # golden, registry, service, document
    load_mode = db.Column(db.String(20), default="batch")
    last_loaded_at = db.Column(db.DateTime)


class Family(db.Model):
    __tablename__ = "families"
    family_id = db.Column(db.String(20), primary_key=True)
    head_citizen_id = db.Column(db.String(20))
    address = db.Column(db.String(200))
    district = db.Column(db.String(60))


class Citizen(db.Model):
    __tablename__ = "citizens"
    citizen_id = db.Column(db.String(20), primary_key=True)
    family_id = db.Column(db.String(20), db.ForeignKey("families.family_id"))
    name = db.Column(db.String(120))
    dob = db.Column(db.Date)
    gender = db.Column(db.String(10))
    relation = db.Column(db.String(20))               # head, spouse, son, daughter
    whatsapp_no = db.Column(db.String(20))            # e.g. 91XXXXXXXXXX
    residence_since = db.Column(db.Integer)           # year
    annual_income = db.Column(db.Integer)
    occupation = db.Column(db.String(60))
    opted_out = db.Column(db.Boolean, default=False)


class EsebaRegistration(db.Model):
    __tablename__ = "eseba_registrations"
    citizen_id = db.Column(db.String(20), db.ForeignKey("citizens.citizen_id"), primary_key=True)
    eseba_user_id = db.Column(db.String(30))
    registered_at = db.Column(db.DateTime, default=now)


class CitizenDocument(db.Model):
    __tablename__ = "citizen_documents"
    id = db.Column(db.Integer, primary_key=True)
    citizen_id = db.Column(db.String(20), db.ForeignKey("citizens.citizen_id"))
    doc_type = db.Column(db.String(30))               # photo, voter_id, id_proof, jamabandi_patta, income_proof
    status = db.Column(db.String(15))                 # available, missing, expired
    updated_at = db.Column(db.DateTime, default=now)


class ExistingCertificate(db.Model):
    __tablename__ = "existing_certificates"
    id = db.Column(db.Integer, primary_key=True)
    citizen_id = db.Column(db.String(20), db.ForeignKey("citizens.citizen_id"))
    service_code = db.Column(db.String(10))
    certificate_no = db.Column(db.String(30))
    issued_at = db.Column(db.Date)
    valid_till = db.Column(db.Date)


# ---------------- Layer 2: Ingestion ----------------
class IngestionRun(db.Model):
    __tablename__ = "ingestion_runs"
    run_id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.String(40))
    rows_read = db.Column(db.Integer, default=0)
    rows_loaded = db.Column(db.Integer, default=0)
    rows_rejected = db.Column(db.Integer, default=0)
    started_at = db.Column(db.DateTime, default=now)
    finished_at = db.Column(db.DateTime)


# ---------------- Layer 3: Rule engine ----------------
class Service(db.Model):
    __tablename__ = "services"
    service_code = db.Column(db.String(10), primary_key=True)
    name = db.Column(db.String(120))
    mode = db.Column(db.String(20), default="proactive")
    sla_hours = db.Column(db.Integer, default=24)
    portal_url = db.Column(db.String(200))


class ServiceDocument(db.Model):
    __tablename__ = "service_documents"
    id = db.Column(db.Integer, primary_key=True)
    service_code = db.Column(db.String(10))
    doc_type = db.Column(db.String(30))
    mandatory = db.Column(db.Boolean, default=True)
    min_age = db.Column(db.Integer)                   # document applies only from this age (e.g. Voter ID: 18)


class EligibilityRule(db.Model):
    __tablename__ = "eligibility_rules"
    rule_id = db.Column(db.Integer, primary_key=True)
    service_code = db.Column(db.String(10))
    rule_json = db.Column(db.JSON)
    message = db.Column(db.String(200))


class EligibilityResult(db.Model):
    __tablename__ = "eligibility_results"
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.String(40))
    citizen_id = db.Column(db.String(20))
    service_code = db.Column(db.String(10))
    outcome = db.Column(db.String(20))                # eligible, not_registered, document_missing, not_eligible
    reasons = db.Column(db.JSON)
    missing_docs = db.Column(db.JSON)
    trigger = db.Column(db.String(30), default="scheduled")   # scheduled, citizen, registration_completed, document_updated
    run_at = db.Column(db.DateTime, default=now)


# ---------------- Layer 4: Bot configuration ----------------
class BotJourney(db.Model):
    __tablename__ = "bot_journeys"
    journey_code = db.Column(db.String(30), primary_key=True)
    outcome = db.Column(db.String(20))
    service_code = db.Column(db.String(10))
    steps = db.Column(db.Text)                        # YAML
    reminder_days = db.Column(db.Integer, default=7)
    max_reminders = db.Column(db.Integer, default=2)
    active = db.Column(db.Boolean, default=True)


class MessageTemplate(db.Model):
    __tablename__ = "message_templates"
    template_code = db.Column(db.String(40), primary_key=True)
    journey_code = db.Column(db.String(30))
    language = db.Column(db.String(10), default="en")
    body = db.Column(db.Text)
    buttons = db.Column(db.JSON)
    channel = db.Column(db.String(15), default="whatsapp")


# ---------------- Layer 5: Consumption / transactions ----------------
class Notification(db.Model):
    __tablename__ = "notifications"
    notification_id = db.Column(db.Integer, primary_key=True)
    citizen_id = db.Column(db.String(20))
    service_code = db.Column(db.String(10))
    journey_code = db.Column(db.String(30))
    channel = db.Column(db.String(15))
    template_code = db.Column(db.String(40))
    reminder_no = db.Column(db.Integer, default=0)
    deep_link_token = db.Column(db.String(64))
    provider_msg_id = db.Column(db.String(120))
    status = db.Column(db.String(20), default="queued")
    created_at = db.Column(db.DateTime, default=now)


class ConversationState(db.Model):
    __tablename__ = "conversation_state"
    whatsapp_no = db.Column(db.String(20), primary_key=True)
    citizen_id = db.Column(db.String(20))
    service_code = db.Column(db.String(10))
    journey_code = db.Column(db.String(30))
    state = db.Column(db.String(30), default="IDLE")
    context = db.Column(db.JSON, default=dict)
    last_inbound_at = db.Column(db.DateTime)


class Consent(db.Model):
    __tablename__ = "consents"
    consent_id = db.Column(db.Integer, primary_key=True)
    citizen_id = db.Column(db.String(20))
    service_code = db.Column(db.String(10))
    declaration_text = db.Column(db.Text)
    decision = db.Column(db.String(15))
    otp_verified = db.Column(db.Boolean, default=False)
    reference_no = db.Column(db.String(30))
    channel = db.Column(db.String(15), default="whatsapp")
    created_at = db.Column(db.DateTime, default=now)


class Otp(db.Model):
    __tablename__ = "otp"
    otp_id = db.Column(db.Integer, primary_key=True)
    citizen_id = db.Column(db.String(20))
    otp_hash = db.Column(db.String(128))
    expires_at = db.Column(db.DateTime)
    attempts = db.Column(db.Integer, default=0)


class Application(db.Model):
    __tablename__ = "applications"
    application_no = db.Column(db.String(30), primary_key=True)
    citizen_id = db.Column(db.String(20))
    service_code = db.Column(db.String(10))
    status = db.Column(db.String(25), default="submitted")
    officer_action = db.Column(db.String(20))
    created_at = db.Column(db.DateTime, default=now)


class Certificate(db.Model):
    __tablename__ = "certificates"
    certificate_no = db.Column(db.String(30), primary_key=True)
    application_no = db.Column(db.String(30))
    pdf_path = db.Column(db.String(200))              # kept for reference; the PDF itself is in pdf_data
    file_token = db.Column(db.String(64), index=True)
    pdf_data = db.Column(db.LargeBinary)
    qr_token = db.Column(db.String(64))
    issued_at = db.Column(db.DateTime, default=now)


# ---------------- Audit ----------------
class MessageLog(db.Model):
    __tablename__ = "message_log"
    id = db.Column(db.Integer, primary_key=True)
    direction = db.Column(db.String(5))               # in, out
    whatsapp_no = db.Column(db.String(20))
    provider_msg_id = db.Column(db.String(120), index=True)
    event_type = db.Column(db.String(30))             # text, button, status, template, ...
    payload = db.Column(db.JSON)
    created_at = db.Column(db.DateTime, default=now)
