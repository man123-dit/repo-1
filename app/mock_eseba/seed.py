"""Idempotent seed data for the mock e-Seba Manipur API tables.
Uses real master IDs captured from https://esebadepartment.mn.gov.in.
"""
from datetime import date, datetime

from ..extensions import db
from .models import (
    MockAddress,
    MockApplicationSubmission,
    MockCertificateIssued,
    MockCircle,
    MockCitizen,
    MockDepartment,
    MockDepartmentApplicationProcess,
    MockDistrict,
    MockDomicileDetail,
    MockIncomeDetail,
    MockOffice,
    MockPrcDetail,
    MockService,
    MockSubDivision,
    MockSubmissionProcess,
)

# Real Manipur district IDs from GET /api/Districts
DISTRICTS = [
    (3, "Bishnupur"),
    (4, "Chandel"),
    (6, "Churachandpur"),
    (2, "Imphal East"),
    (1, "Imphal West"),
    (11, "Jiribam"),
    (10, "Kakching"),
    (13, "Kamjong"),
    (7, "Kangpokpi"),
    (16, "Noney"),
    (12, "Pherzawl"),
    (5, "Senapati"),
    (15, "Tamenglong"),
    (14, "Tengnoupal"),
    (9, "Thoubal"),
    (8, "Ukhrul"),
]

# Real Senapati subdivisions from GET /api/SubDivisions?districtId=5
SENAPATI_SUBDIVISIONS = [
    (14, 5, "Chilivai Phaibung"),
    (15, 5, "Lairouching"),
    (16, 5, "Paomata"),
    (17, 5, "Purul"),
    (18, 5, "Senapati"),
    (19, 5, "Song Song"),
    (20, 5, "Tadubi"),
    (21, 5, "Willong"),
]

# Real circles + sample Imphal West subdivision/circle for local testing
CIRCLES = [
    (31, 18, "Senapati"),
    (1, 1, "Lamphelpat"),
]

OFFICES = [
    (30, "SDO Senapati", 5),
    (1, "SDO Lamphelpat", 5),
]


def seed_mock_eseba(reset: bool = False) -> dict:
    if reset:
        mock_tables = [
            tbl for name, tbl in db.metadata.tables.items() if name.startswith("mock_")
        ]
        db.metadata.drop_all(bind=db.engine, tables=mock_tables)
        db.metadata.create_all(bind=db.engine, tables=mock_tables)

    if MockDepartment.query.count() == 0:
        db.session.add(MockDepartment(department_id=5, department_name="Revenue Department", is_active=True))
        db.session.flush()

    if MockService.query.count() == 0:
        db.session.add_all([
            MockService(service_id=1, department_id=5, service_name="Permanent Resident Certificate", is_active=True),
            MockService(service_id=2, department_id=5, service_name="Domicile Certificate", is_active=True),
            MockService(service_id=3, department_id=5, service_name="Income Certificate", is_active=True),
            MockService(service_id=4, department_id=5, service_name="Caste Certificate", is_active=True),
        ])
        db.session.flush()

    if MockDistrict.query.count() == 0:
        db.session.add_all([MockDistrict(id=did, name=name, is_active=True) for did, name in DISTRICTS])
        db.session.flush()

    if MockSubDivision.query.count() == 0:
        subs = [MockSubDivision(id=sid, district_id=did, name=name, is_active=True)
                for sid, did, name in SENAPATI_SUBDIVISIONS]
        subs.append(MockSubDivision(id=1, district_id=1, name="Lamphelpat", is_active=True))
        db.session.add_all(subs)
        db.session.flush()

    if MockCircle.query.count() == 0:
        db.session.add_all([MockCircle(id=cid, subdivision_id=sid, name=name, is_active=True)
                            for cid, sid, name in CIRCLES])
        db.session.flush()

    if MockOffice.query.count() == 0:
        db.session.add_all([MockOffice(id=oid, name=name, department_id=dept_id, is_active=True)
                            for oid, name, dept_id in OFFICES])
        db.session.flush()

    if MockCitizen.query.count() == 0:
        db.session.add_all([
            MockCitizen(
                citizen_id=10560,
                manipur_citizen_id="MN-2026-10560",
                mobile_number="9876543210",
                full_name="Mayengbam Santa",
                first_name="Mayengbam",
                middle_name="Santa",
                last_name="",
                father_name="Mayengbam Rajeshwor Singh",
                mother_name="Mayengbam Rajeshwari Devi",
                gender="Male",
                marital_status="Unmarried",
                date_of_birth=date(1998, 1, 3),
                email="mayengbamsantasingh@gmail.com",
                aadhaar_no="911802441271",
                religion="Sanamahism",
                other_religion="",
                area="Rural",
                username="mayengbam.santa",
                photo_path="/files/photos/10560.png",
                type="citizen",
                is_active=True,
            ),
            MockCitizen(
                citizen_id=10561,
                manipur_citizen_id="MN-2026-10561",
                mobile_number="9876543211",
                full_name="Laishram Bembem Devi",
                first_name="Laishram",
                middle_name="Bembem",
                last_name="Devi",
                father_name="Laishram Tomba Singh",
                mother_name="Laishram Sanatombi Devi",
                gender="Female",
                marital_status="Unmarried",
                date_of_birth=date(2000, 5, 14),
                email="bembem.demo@example.com",
                aadhaar_no="911802449999",
                religion="Hinduism",
                other_religion="",
                area="Urban",
                username="laishram.bembem",
                photo_path="/files/photos/10561.png",
                type="citizen",
                is_active=True,
            ),
            MockCitizen(
                citizen_id=10562,
                manipur_citizen_id="MN-2026-10562",
                mobile_number="9876543212",
                full_name="Thokchom Inactive User",
                first_name="Thokchom",
                last_name="User",
                gender="Male",
                date_of_birth=date(1995, 3, 20),
                username="thokchom.inactive",
                type="citizen",
                is_active=False,
            ),
            # Mirror DEMO1-DEMO5 from eseba_seed.py so /assist personas work against local mock API
            MockCitizen(citizen_id=20001, manipur_citizen_id="DEMO1", mobile_number="9000000001",
                        full_name="Laishram Thoibi Devi", first_name="Laishram", middle_name="Thoibi",
                        last_name="Devi", father_name="Ningthoujam Rajen Singh", gender="Female",
                        date_of_birth=date(2009, 1, 10), email="demo1@example.com", aadhaar_no="999900020001",
                        username="demo1", type="citizen", is_active=True),
            MockCitizen(citizen_id=20002, manipur_citizen_id="DEMO2", mobile_number="9000000002",
                        full_name="Ningthoujam Rajen Singh", first_name="Ningthoujam", middle_name="Rajen",
                        last_name="Singh", gender="Male", date_of_birth=date(1980, 5, 12),
                        email="demo2@example.com", aadhaar_no="999900020002", username="demo2",
                        type="citizen", is_active=True),
            MockCitizen(citizen_id=20003, manipur_citizen_id="DEMO3", mobile_number="9000000003",
                        full_name="Thokchom Linthoi Devi", first_name="Thokchom", middle_name="Linthoi",
                        last_name="Devi", gender="Female", date_of_birth=date(1996, 8, 20),
                        email="demo3@example.com", aadhaar_no="999900020003", username="demo3",
                        type="citizen", is_active=True),
            MockCitizen(citizen_id=20004, manipur_citizen_id="DEMO4", mobile_number="9000000004",
                        full_name="Haobam Naoba Singh", first_name="Haobam", middle_name="Naoba",
                        last_name="Singh", gender="Male", date_of_birth=date(1992, 3, 15),
                        email="demo4@example.com", aadhaar_no="999900020004", username="demo4",
                        type="citizen", is_active=True),
            MockCitizen(citizen_id=20005, manipur_citizen_id="DEMO5", mobile_number="9000000005",
                        full_name="Oinam Bijoy Singh", first_name="Oinam", middle_name="Bijoy",
                        last_name="Singh", gender="Male", date_of_birth=date(1988, 11, 4),
                        email="demo5@example.com", aadhaar_no="999900020005", username="demo5",
                        type="citizen", is_active=True),
        ])
        db.session.flush()

    if MockApplicationSubmission.query.count() == 0:
        sub_prc = MockApplicationSubmission(
            app_submission_id=188132,
            citizen_id=10560,
            service_id=1,
            application_no="16/202611210001",
            salutation="Mr.",
            applicant_name="Mayengbam Santa",
            first_name="Mayengbam",
            middle_name="Santa",
            last_name="",
            father_name="Mayengbam Rajeshwor Singh",
            mother_name="Mayengbam Rajeshwari Devi",
            gender="Male",
            marital_status="Unmarried",
            date_of_birth=date(1998, 1, 3),
            email="mayengbamsantasingh@gmail.com",
            mobile_no="9876543210",
            aadhaar_no="911802441271",
            religion="Sanamahism",
            area="Rural",
            issuing_authority="DC Office",
            type="Citizen",
            submitted_by="Self",
            is_same_as_permanent=True,
            entered_by_user_id=10560,
            updated_by_user_id=10560,
            is_active=True,
        )
        sub_inc = MockApplicationSubmission(
            app_submission_id=188133,
            citizen_id=10561,
            service_id=3,
            application_no="16/202611210002",
            salutation="Ms.",
            applicant_name="Laishram Bembem Devi",
            first_name="Laishram",
            middle_name="Bembem",
            last_name="Devi",
            father_name="Laishram Tomba Singh",
            mother_name="Laishram Sanatombi Devi",
            gender="Female",
            marital_status="Unmarried",
            date_of_birth=date(2000, 5, 14),
            email="bembem.demo@example.com",
            mobile_no="9876543211",
            aadhaar_no="911802449999",
            religion="Hinduism",
            area="Urban",
            issuing_authority="SDO Office",
            type="Citizen",
            submitted_by="Self",
            is_same_as_permanent=True,
            entered_by_user_id=10561,
            updated_by_user_id=10561,
            is_active=True,
        )
        db.session.add_all([sub_prc, sub_inc])
        db.session.flush()

        db.session.add_all([
            MockSubmissionProcess(
                app_submission_id=188132, service_id=1, citizen_id=10560, department_id=5,
                office_id=1, circle_id=1, application_no="16/202611210001", step="3", status="Approved",
            ),
            MockSubmissionProcess(
                app_submission_id=188133, service_id=3, citizen_id=10561, department_id=5,
                office_id=1, circle_id=1, application_no="16/202611210002", step="3", status="Submitted",
            ),
            MockAddress(
                app_submission_id=188132,
                present_house_no="45",
                present_locality="Singjamei",
                present_subdivision_id=1,
                present_district_id=1,
                present_pincode="795008",
                present_po="Singjamei",
                present_ps="Singjamei",
                present_circle=1,
                is_same_as_permanent=True,
                permanent_house_no="45",
                permanent_locality="Singjamei",
                permanent_subdivision_id=1,
                permanent_district_id=1,
                permanent_pincode="795008",
                permanent_po="Singjamei",
                permanent_ps="Singjamei",
                permanent_circle=1,
                assembly_constituency="20-Langthabal",
            ),
            MockPrcDetail(
                app_submission_id=188132,
                epic_no="MN1234567",
                electoral_no="ER-001",
                date_of_birth=date(1998, 1, 3),
                purpose="Employment",
                place_of_birth="Imphal West",
                district_id=1,
                residing_date=date(1998, 1, 3),
                staying_duration="28 years",
            ),
            MockIncomeDetail(
                app_submission_id=188133,
                employer_name="Self Employed",
                employer_address="Imphal East",
                employer_mobile_no="9876543211",
                reason="Scholarship",
                occupation="Teacher",
                yearly_income="180000",
                other_income="No",
            ),
            MockDepartmentApplicationProcess(
                application_no="16/202611210001",
                app_submission_id=188132,
                service_id=1,
                status="Approved",
                notes="Digitally signed certificate issued.",
                remarks="Verified by SDO.",
                created_at=datetime(2026, 11, 21, 10, 30, 0),
            ),
            MockDepartmentApplicationProcess(
                application_no="16/202611210002",
                app_submission_id=188133,
                service_id=3,
                status="Submitted",
                notes="Acknowledgement receipt has been generated.",
                remarks="",
                created_at=datetime(2026, 11, 21, 11, 15, 0),
            ),
            MockCertificateIssued(
                application_no="16/202611210001",
                app_submission_id=188132,
                digital_signed_pdf_path="/files/Certificate/2026/11/16_202611210001.pdf",
                issued_at=datetime(2026, 11, 22, 9, 0, 0),
            ),
        ])

    db.session.commit()
    return {
        "departments": MockDepartment.query.count(),
        "services": MockService.query.count(),
        "districts": MockDistrict.query.count(),
        "subdivisions": MockSubDivision.query.count(),
        "circles": MockCircle.query.count(),
        "offices": MockOffice.query.count(),
        "citizens": MockCitizen.query.count(),
        "submissions": MockApplicationSubmission.query.count(),
        "certificates": MockCertificateIssued.query.count(),
    }
