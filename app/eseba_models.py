"""Source layer: the e-Seba Manipur tables used by the Income and Permanent Resident (Domicile)
services, with the column names of the e-Seba database schema (only the columns these two
services need). Tables carry the prefix es_ so they do not clash with the PoC working tables.

gr_residence is the one table that does not come from e-Seba: it stands for the Golden Record,
which says since when a resident has lived in Manipur.
"""
from datetime import datetime

from .extensions import db


def now():
    return datetime.utcnow()


# bigint in PostgreSQL (as in e-Seba); INTEGER in SQLite so that ids still auto-increment locally
BigId = db.BigInteger().with_variant(db.Integer(), "sqlite")


# ---------------- Masters ----------------
class EsDistrict(db.Model):
    __tablename__ = "es_district"
    district_id = db.Column(BigId, primary_key=True)
    district_name = db.Column(db.Text, nullable=False, unique=True)
    district_code = db.Column(db.String(10))
    is_active = db.Column(db.Boolean, default=True)


class EsSubdivision(db.Model):
    __tablename__ = "es_subdivision"
    subdivision_id = db.Column(BigId, primary_key=True)
    district_id = db.Column(db.BigInteger, db.ForeignKey("es_district.district_id"))
    subdivision_name = db.Column(db.Text, nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class EsOffice(db.Model):
    __tablename__ = "es_office"
    office_id = db.Column(BigId, primary_key=True)
    office_name = db.Column(db.Text, nullable=False)
    district_id = db.Column(db.BigInteger, db.ForeignKey("es_district.district_id"))
    subdivision_id = db.Column(db.BigInteger, db.ForeignKey("es_subdivision.subdivision_id"))
    office_type = db.Column(db.Text)
    contact_person = db.Column(db.Text)
    code = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True)


class EsService(db.Model):
    __tablename__ = "es_service"
    service_id = db.Column(BigId, primary_key=True)
    service_code = db.Column(db.BigInteger, nullable=False)
    department_id = db.Column(db.BigInteger)
    service_name = db.Column(db.Text, nullable=False)
    is_active = db.Column(db.Boolean, default=True)


# ---------------- Citizen and household ----------------
class EsHousehold(db.Model):
    __tablename__ = "es_household"
    household_id = db.Column(BigId, primary_key=True)
    household_code = db.Column(db.Text)
    house_no = db.Column(db.Text)
    census_year = db.Column(db.BigInteger)
    state_code = db.Column(db.Text, default="14")
    district_code = db.Column(db.Text)
    subdivision = db.Column(db.Text)
    village_town_code = db.Column(db.Text)
    address_line = db.Column(db.Text)


class EsCitizen(db.Model):
    """e-Seba citizen. A blank username means the resident is known (Golden Record import)
    but has not registered on the e-Seba portal."""
    __tablename__ = "es_citizen"
    citizen_id = db.Column(BigId, primary_key=True)
    manipur_citizen_id = db.Column(db.Text, unique=True, index=True)
    mobile_number = db.Column(db.Text, nullable=False)
    full_name = db.Column(db.Text)
    first_name = db.Column(db.Text)
    last_name = db.Column(db.Text)
    father_name = db.Column(db.Text)
    mother_name = db.Column(db.Text)
    gender = db.Column(db.Text)
    marital_status = db.Column(db.Text)
    date_of_birth = db.Column(db.Date)
    religion = db.Column(db.Text)
    area = db.Column(db.Text)                          # Urban / Rural
    caste = db.Column(db.Text)
    house_no = db.Column(db.Text)
    permanent_address_line = db.Column(db.Text)        # locality
    permanent_city_town = db.Column(db.Text)
    permanent_district_id = db.Column(db.BigInteger, db.ForeignKey("es_district.district_id"))
    permanent_subdivision_id = db.Column(db.BigInteger, db.ForeignKey("es_subdivision.subdivision_id"))
    permanent_po = db.Column(db.Text)
    permanent_ps = db.Column(db.Text)
    permanent_pincode = db.Column(db.Text)
    epic_no = db.Column(db.Text)
    household_id = db.Column(db.BigInteger, db.ForeignKey("es_household.household_id"))
    deceased = db.Column(db.Boolean, default=False)
    username = db.Column(db.Text, nullable=False, default="")
    password_hash = db.Column(db.Text, nullable=False, default="")
    type = db.Column(db.Text)                          # portal_user / golden_record_import
    other_field1 = db.Column(db.Text)                  # PoC use: relationship with head of family
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=now)


class GrResidence(db.Model):
    """Golden Record: residence history used for the Permanent Resident (Domicile) rule."""
    __tablename__ = "gr_residence"
    citizen_id = db.Column(BigId, db.ForeignKey("es_citizen.citizen_id"), primary_key=True)
    residing_date = db.Column(db.Date)                 # living in Manipur since
    source = db.Column(db.Text, default="Golden Record")


# ---------------- Applications and documents ----------------
class EsApplicationSubmission(db.Model):
    __tablename__ = "es_application_submission"
    app_submission_id = db.Column(BigId, primary_key=True)
    citizen_id = db.Column(db.BigInteger, db.ForeignKey("es_citizen.citizen_id"), index=True)
    service_id = db.Column(db.BigInteger, db.ForeignKey("es_service.service_id"))
    application_no = db.Column(db.Text)
    mobile_number = db.Column(db.Text, nullable=False)
    full_name = db.Column(db.Text)
    father_name = db.Column(db.Text)
    gender = db.Column(db.Text)
    date_of_birth = db.Column(db.Date)
    salutation = db.Column(db.Text)
    relationship_with_applicant = db.Column(db.Text)
    relationship_name = db.Column(db.Text)
    type = db.Column(db.Text)                          # profile / proactive / online
    submitted_by = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)


class EsAttachment(db.Model):
    __tablename__ = "es_attachment"
    attachment_id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(db.BigInteger, db.ForeignKey("es_application_submission.app_submission_id"),
                                  index=True)
    document_type = db.Column(db.Text)                 # photo, voter_id, id_proof, jamabandi_patta, income_proof
    document_name = db.Column(db.Text)
    file_name = db.Column(db.Text)
    uploaded_at = db.Column(db.DateTime, default=now)
    is_active = db.Column(db.Boolean, default=True)


class EsIncomeDetail(db.Model):
    __tablename__ = "es_income_detail"
    income_id = db.Column(BigId, primary_key=True)
    citizen_id = db.Column(db.BigInteger, db.ForeignKey("es_citizen.citizen_id"), index=True)
    app_submission_id = db.Column(db.BigInteger)
    occupation = db.Column(db.Text)
    yearly_income = db.Column(db.Text)
    employer_name = db.Column(db.Text)
    other_income = db.Column(db.Boolean, default=False)
    other_income_source = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)


class EsPrcDetail(db.Model):
    __tablename__ = "es_prc_detail"
    prc_id = db.Column(BigId, primary_key=True)
    citizen_id = db.Column(db.BigInteger, db.ForeignKey("es_citizen.citizen_id"), index=True)
    app_submission_id = db.Column(db.BigInteger)
    epic_no = db.Column(db.Text)
    date_of_birth = db.Column(db.Date)
    purpose = db.Column(db.Text)
    place_of_birth = db.Column(db.Text)
    district_id = db.Column(db.BigInteger)
    residing_date = db.Column(db.Date)
    staying_duration = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)


class EsCertificateIssued(db.Model):
    __tablename__ = "es_certificate_issued"
    cert_issued_id = db.Column(BigId, primary_key=True)
    citizen_id = db.Column(db.BigInteger, db.ForeignKey("es_citizen.citizen_id"), index=True)
    app_submission_id = db.Column(db.BigInteger)
    application_no = db.Column(db.Text)
    cert_name = db.Column(db.Text)                     # Income Certificate / Permanent Resident Certificate
    service_id = db.Column(db.Text)
    cert_slno = db.Column(db.Text)
    issued_by_office_id = db.Column(db.BigInteger)
    cert_issueplace = db.Column(db.Text)
    issue_date = db.Column(db.Date)
    expiry_date = db.Column(db.Date)
    status = db.Column(db.Text)
    username = db.Column(db.Text)
    applicant_occupation = db.Column(db.Text)
    yearly_income = db.Column(db.Text)
    amount_words = db.Column(db.Text)
    financial_year = db.Column(db.Text)
    issued_by = db.Column(db.Text)
    issuer_designation = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)


# Source table name -> (model, name in the e-Seba schema), shown on the admin Data page
SOURCE_TABLES = [
    ("es_district", EsDistrict, "district"),
    ("es_subdivision", EsSubdivision, "subdivision"),
    ("es_office", EsOffice, "office"),
    ("es_service", EsService, "service"),
    ("es_household", EsHousehold, "household"),
    ("es_citizen", EsCitizen, "citizen"),
    ("gr_residence", GrResidence, "Golden Record (residence)"),
    ("es_application_submission", EsApplicationSubmission, "application_submission"),
    ("es_attachment", EsAttachment, "attachment"),
    ("es_income_detail", EsIncomeDetail, "income_detail"),
    ("es_prc_detail", EsPrcDetail, "prc_detail"),
    ("es_certificate_issued", EsCertificateIssued, "certificate_issued"),
]
