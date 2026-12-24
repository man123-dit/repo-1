"""Database models mirroring the e-Seba Manipur ASP.NET Core / EF Core / PostgreSQL APIs.

Table names are prefixed with `mock_` so they coexist safely with the existing PoC tables
(`citizens`, `es_*`, etc.) inside the same SQLite or PostgreSQL database.
"""
from datetime import datetime

from ..extensions import db

BigId = db.BigInteger().with_variant(db.Integer(), "sqlite")


def utcnow():
    return datetime.utcnow()


# ---------------- Master tables ----------------
class MockDepartment(db.Model):
    __tablename__ = "mock_departments"
    department_id = db.Column(BigId, primary_key=True)
    department_name = db.Column(db.String(200), nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class MockService(db.Model):
    __tablename__ = "mock_services"
    service_id = db.Column(BigId, primary_key=True)
    department_id = db.Column(db.BigInteger, db.ForeignKey("mock_departments.department_id"), nullable=False)
    service_name = db.Column(db.String(200), nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class MockDistrict(db.Model):
    __tablename__ = "mock_districts"
    id = db.Column(BigId, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class MockSubDivision(db.Model):
    __tablename__ = "mock_subdivisions"
    id = db.Column(BigId, primary_key=True)
    district_id = db.Column(db.BigInteger, db.ForeignKey("mock_districts.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class MockCircle(db.Model):
    __tablename__ = "mock_circles"
    id = db.Column(BigId, primary_key=True)
    subdivision_id = db.Column(db.BigInteger, db.ForeignKey("mock_subdivisions.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class MockOffice(db.Model):
    __tablename__ = "mock_offices"
    id = db.Column(BigId, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    department_id = db.Column(db.BigInteger, default=5)
    is_active = db.Column(db.Boolean, default=True)


# ---------------- Citizens ----------------
class MockCitizen(db.Model):
    __tablename__ = "mock_citizens"
    citizen_id = db.Column(BigId, primary_key=True)
    manipur_citizen_id = db.Column(db.String(64), unique=True, index=True)
    mobile_number = db.Column(db.String(15), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(200))
    first_name = db.Column(db.String(100))
    middle_name = db.Column(db.String(100))
    last_name = db.Column(db.String(100))
    father_name = db.Column(db.String(200))
    mother_name = db.Column(db.String(200))
    gender = db.Column(db.String(30))
    marital_status = db.Column(db.String(30))
    date_of_birth = db.Column(db.Date)
    email = db.Column(db.String(200))
    aadhaar_no = db.Column(db.String(30))
    religion = db.Column(db.String(80))
    other_religion = db.Column(db.String(100), default="")
    area = db.Column(db.String(40))
    username = db.Column(db.String(100))
    photo_path = db.Column(db.String(300))
    type = db.Column(db.String(50), default="Citizen")
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


# ---------------- Applications & workflow ----------------
class MockApplicationSubmission(db.Model):
    __tablename__ = "mock_application_submissions"
    app_submission_id = db.Column(BigId, primary_key=True)
    citizen_id = db.Column(db.BigInteger, db.ForeignKey("mock_citizens.citizen_id"), index=True, nullable=False)
    service_id = db.Column(db.BigInteger, db.ForeignKey("mock_services.service_id"), nullable=False)
    application_no = db.Column(db.String(80), index=True)
    salutation = db.Column(db.String(20))
    applicant_name = db.Column(db.String(200))
    first_name = db.Column(db.String(100))
    middle_name = db.Column(db.String(100))
    last_name = db.Column(db.String(100))
    father_name = db.Column(db.String(200))
    mother_name = db.Column(db.String(200))
    spouse = db.Column(db.String(200))
    gender = db.Column(db.String(30))
    marital_status = db.Column(db.String(30))
    date_of_birth = db.Column(db.Date)
    relationship_with_applicant = db.Column(db.String(80))
    relationship_name = db.Column(db.String(200))
    email = db.Column(db.String(200))
    mobile_no = db.Column(db.String(15), nullable=False)
    aadhaar_no = db.Column(db.String(30))
    religion = db.Column(db.String(80))
    other_religion = db.Column(db.String(100), default="")
    area = db.Column(db.String(40))
    category_process = db.Column(db.BigInteger)
    issuing_authority = db.Column(db.String(120))
    type = db.Column(db.String(60), default="Citizen")
    submitted_by = db.Column(db.String(60), default="Self")
    is_same_as_permanent = db.Column(db.Boolean, default=False)
    other1 = db.Column(db.String(200))
    other2 = db.Column(db.String(200))
    entered_by_user_id = db.Column(db.BigInteger)
    updated_by_user_id = db.Column(db.BigInteger)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class MockSubmissionProcess(db.Model):
    __tablename__ = "mock_submission_processes"
    id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), unique=True, nullable=False
    )
    service_id = db.Column(db.BigInteger, db.ForeignKey("mock_services.service_id"), nullable=False)
    citizen_id = db.Column(db.BigInteger, db.ForeignKey("mock_citizens.citizen_id"))
    department_id = db.Column(db.BigInteger, default=5)
    office_id = db.Column(db.BigInteger)
    circle_id = db.Column(db.BigInteger)
    application_no = db.Column(db.String(80))
    step = db.Column(db.String(20), default="0")
    status = db.Column(db.String(60), default="Pending")
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class MockAddress(db.Model):
    __tablename__ = "mock_addresses"
    address_id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), unique=True, nullable=False
    )
    present_house_no = db.Column(db.String(100))
    present_locality = db.Column(db.String(200))
    present_subdivision_id = db.Column(db.BigInteger)
    present_district_id = db.Column(db.BigInteger)
    present_pincode = db.Column(db.String(12))
    present_po = db.Column(db.String(120))
    present_ps = db.Column(db.String(120))
    present_circle = db.Column(db.BigInteger)
    is_same_as_permanent = db.Column(db.Boolean, default=False)
    permanent_house_no = db.Column(db.String(100))
    permanent_locality = db.Column(db.String(200))
    permanent_subdivision_id = db.Column(db.BigInteger)
    permanent_district_id = db.Column(db.BigInteger)
    permanent_pincode = db.Column(db.String(12))
    permanent_po = db.Column(db.String(120))
    permanent_ps = db.Column(db.String(120))
    permanent_circle = db.Column(db.BigInteger)
    assembly_constituency = db.Column(db.String(120))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


# ---------------- Service-specific detail tables ----------------
class MockPrcDetail(db.Model):
    __tablename__ = "mock_prc_details"
    id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), unique=True, nullable=False
    )
    epic_no = db.Column(db.String(60))
    electoral_no = db.Column(db.String(60))
    date_of_birth = db.Column(db.Date)
    purpose = db.Column(db.String(200))
    place_of_birth = db.Column(db.String(200))
    district_id = db.Column(db.BigInteger)
    other_place = db.Column(db.String(200))
    residing_date = db.Column(db.Date)
    staying_duration = db.Column(db.String(100))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class MockDomicileDetail(db.Model):
    __tablename__ = "mock_domicile_details"
    id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), unique=True, nullable=False
    )
    epic_no = db.Column(db.String(60))
    electoral_no = db.Column(db.String(60))
    issued_before = db.Column(db.String(20))
    purpose = db.Column(db.String(200))
    type = db.Column(db.String(100))
    date_of_birth = db.Column(db.Date)
    place_of_birth = db.Column(db.String(200))
    district_id = db.Column(db.BigInteger)
    other_place = db.Column(db.String(200))
    residing_date = db.Column(db.Date)
    staying_duration = db.Column(db.String(100))
    owner_of_property = db.Column(db.String(20))
    property_detail = db.Column(db.String(300))
    residing_duration = db.Column(db.String(100))
    education = db.Column(db.String(20))
    exam_name = db.Column(db.String(150))
    subject_name = db.Column(db.String(150))
    board_university = db.Column(db.String(200))
    year_of_passing = db.Column(db.String(10))
    certificate_no = db.Column(db.String(100))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class MockIncomeDetail(db.Model):
    __tablename__ = "mock_income_details"
    id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), unique=True, nullable=False
    )
    employer_name = db.Column(db.String(200))
    employer_address = db.Column(db.String(300))
    employer_mobile_no = db.Column(db.String(20))
    reason = db.Column(db.String(200))
    occupation = db.Column(db.String(120))
    yearly_income = db.Column(db.String(50))
    other_income = db.Column(db.String(20))
    other_income_detail = db.Column(db.String(300))
    other_income_source = db.Column(db.String(200))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class MockCasteDetail(db.Model):
    __tablename__ = "mock_caste_details"
    id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), unique=True, nullable=False
    )
    date_of_birth = db.Column(db.Date)
    purpose = db.Column(db.String(200))
    place_of_birth = db.Column(db.String(200))
    district_id = db.Column(db.BigInteger)
    other_place = db.Column(db.String(200))
    father_name = db.Column(db.String(200))
    mother_name = db.Column(db.String(200))
    religion = db.Column(db.String(100))
    other_religion = db.Column(db.String(100))
    clan_name = db.Column(db.String(100))
    tribe = db.Column(db.String(100))
    caste = db.Column(db.String(100))
    sub_caste = db.Column(db.String(100))
    sub_tribe = db.Column(db.String(100))
    serial_no = db.Column(db.String(80))
    certificate_issuance = db.Column(db.String(20))
    certificate_holder_name = db.Column(db.String(200))
    relation_with_applicant = db.Column(db.String(100))
    certificate_no = db.Column(db.String(100))
    date_of_issue = db.Column(db.Date)
    issuing_authority = db.Column(db.String(150))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


# ---------------- Attachments ----------------
class MockAttachment(db.Model):
    __tablename__ = "mock_attachments"
    attachment_id = db.Column(BigId, primary_key=True)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), index=True, nullable=False
    )
    document_type = db.Column(db.String(100), nullable=False)
    document_name = db.Column(db.String(200), nullable=False)
    file_name = db.Column(db.String(200), nullable=False)
    file_path = db.Column(db.String(400), nullable=False)
    uploaded_by_user_id = db.Column(db.BigInteger)
    uploaded_at = db.Column(db.DateTime, default=utcnow)


# ---------------- Department processing & issued certificates ----------------
class MockDepartmentApplicationProcess(db.Model):
    __tablename__ = "mock_department_application_processes"
    id = db.Column(BigId, primary_key=True)
    application_no = db.Column(db.String(80), index=True, nullable=False)
    app_submission_id = db.Column(
        db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"), nullable=False
    )
    service_id = db.Column(db.BigInteger, db.ForeignKey("mock_services.service_id"), nullable=False)
    status = db.Column(db.String(80), nullable=False)
    notes = db.Column(db.Text, default="")
    remarks = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=utcnow)


class MockCertificateIssued(db.Model):
    __tablename__ = "mock_certificate_issueds"
    id = db.Column(BigId, primary_key=True)
    application_no = db.Column(db.String(80), index=True, nullable=False)
    app_submission_id = db.Column(db.BigInteger, db.ForeignKey("mock_application_submissions.app_submission_id"))
    digital_signed_pdf_path = db.Column(db.String(400), nullable=False)
    issued_at = db.Column(db.DateTime, default=utcnow)
