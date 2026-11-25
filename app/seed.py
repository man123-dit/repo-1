"""Synthetic PoC data: ~50 citizens in 15 families across Manipur districts, plus five demo
citizens (one per scenario) linked to the WhatsApp numbers in DEMO_NUMBERS.
Used by scripts/seed_dummy_data.py, scripts/init_db.py and the admin page's Reset button."""
import json
import os
import random
from datetime import date, datetime

from .extensions import db
from .models import (Citizen, CitizenDocument, EligibilityRule, EsebaRegistration, ExistingCertificate,
                     Family, Service, ServiceDocument, SourceRegistry)


DISTRICTS = ["Imphal West", "Imphal East", "Thoubal", "Bishnupur", "Churachandpur"]
SURNAMES = ["Laishram", "Ningthoujam", "Khumanthem", "Thokchom", "Sorokhaibam", "Haobam",
            "Wahengbam", "Yumnam", "Oinam", "Konsam"]
MALE = ["Tomba", "Ibomcha", "Bijoy", "Rakesh", "Sanjoy", "Premjit", "Ibungo", "Rajen", "Naoba", "Suresh"]
FEMALE = ["Sanatombi", "Bembem", "Thoibi", "Ranjita", "Memcha", "Linthoi", "Roshni", "Babysana"]
OCCUPATIONS = ["Farmer", "Teacher", "Shopkeeper", "Driver", "Weaver", "Government employee", "Labourer"]
DOC_TYPES = ["photo", "voter_id", "id_proof", "jamabandi_patta", "income_proof"]

DEMO_DEFAULT = "919000000001,919000000002,919000000003,919000000004,919000000005"


def full_name(surname, gender):
    first = random.choice(MALE if gender == "M" else FEMALE)
    return f"{surname} {first} {'Singh' if gender == 'M' else 'Devi'}"


def add_docs(citizen_id, missing=()):
    for d in DOC_TYPES:
        db.session.add(CitizenDocument(citizen_id=citizen_id, doc_type=d,
                                       status="missing" if d in missing else "available"))


def seed():
    random.seed(42)
    # Close any open transaction first: on PostgreSQL, DROP TABLE waits for locks held by this session
    db.session.commit()
    db.session.close()
    db.engine.dispose()
    db.drop_all()
    db.create_all()

    # Services and their mandatory documents (illustrative, as listed on e-Seba Manipur)
    db.session.add_all([
        Service(service_code="PRC", name="Permanent Resident Certificate", sla_hours=24,
                portal_url="https://esebamanipur.mn.gov.in/"),
        Service(service_code="INC", name="Income Certificate", sla_hours=72,
                portal_url="https://esebamanipur.mn.gov.in/"),
    ])
    for svc, docs in {"PRC": ["photo", "voter_id", "id_proof", "jamabandi_patta"],
                      "INC": ["photo", "voter_id", "id_proof", "jamabandi_patta", "income_proof"]}.items():
        for d in docs:
            db.session.add(ServiceDocument(service_code=svc, doc_type=d, mandatory=True,
                                           min_age=18 if d == "voter_id" else None))

    # Eligibility rules from app/rules/service_rules.json
    rules_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules", "service_rules.json")
    with open(rules_path, encoding="utf-8") as f:
        for svc, rule in json.load(f).items():
            if not svc.startswith("_"):
                db.session.add(EligibilityRule(service_code=svc, rule_json=rule))

    db.session.add_all([
        SourceRegistry(source_id="golden_record", service_code="ALL", source_name="Golden Record",
                       source_type="golden", last_loaded_at=datetime.utcnow()),
        SourceRegistry(source_id="eseba_registry", service_code="ALL", source_name="e-Seba registrations",
                       source_type="registry", last_loaded_at=datetime.utcnow()),
        SourceRegistry(source_id="land_records", service_code="PRC", source_name="Land records",
                       source_type="service", last_loaded_at=datetime.utcnow()),
        SourceRegistry(source_id="income_records", service_code="INC", source_name="Income records",
                       source_type="service", last_loaded_at=datetime.utcnow()),
        SourceRegistry(source_id="document_status", service_code="ALL", source_name="Document status",
                       source_type="document", last_loaded_at=datetime.utcnow()),
    ])

    # Random background population: 15 families, 3 to 4 members each
    cid = 1
    for f in range(1, 16):
        fam_id = f"FAM{f:04d}"
        surname = random.choice(SURNAMES)
        district = random.choice(DISTRICTS)
        db.session.add(Family(family_id=fam_id, address=f"Ward {random.randint(1, 20)}, {district}",
                              district=district))
        db.session.flush()
        income = random.choice([90000, 150000, 240000, 360000, 600000])
        since = random.choice([1985, 1995, 2005, 2012, 2020])
        members = [("head", "M", random.randint(38, 60)), ("spouse", "F", random.randint(35, 55))]
        members += [(random.choice(["son", "daughter"]), None, random.randint(8, 24))
                    for _ in range(random.randint(1, 2))]
        head_id = f"CIT{cid:05d}"
        for rel, g, age in members:
            g = g or ("M" if rel == "son" else "F")
            c_id = f"CIT{cid:05d}"
            cid += 1
            db.session.add(Citizen(citizen_id=c_id, family_id=fam_id, name=full_name(surname, g),
                                   dob=date(date.today().year - age, random.randint(1, 12), random.randint(1, 28)),
                                   gender=g, relation=rel, whatsapp_no=None, residence_since=since,
                                   annual_income=income if rel == "head" else 0,
                                   occupation=random.choice(OCCUPATIONS) if rel in ("head", "spouse") else "Student"))
            db.session.flush()
            if random.random() < 0.7:
                db.session.add(EsebaRegistration(citizen_id=c_id, eseba_user_id=f"ESB{cid:06d}"))
            add_docs(c_id, missing=random.choice([(), (), (), ("jamabandi_patta",), ("income_proof",)]))
        db.session.flush()
        db.session.get(Family, fam_id).head_citizen_id = head_id

    # Five demo citizens, one per scenario, linked to real demo phones
    # DEMO_NUMBERS may list fewer than five numbers: the rest fall back to the defaults,
    # so all five demo citizens always exist (the simulator needs no real phone)
    given = [n.strip() for n in (os.getenv("DEMO_NUMBERS") or "").split(",")]
    default = DEMO_DEFAULT.split(",")
    numbers = [given[i] if i < len(given) and given[i] else default[i] for i in range(len(default))]
    year = date.today().year
    demo = [
        # (id, name, gender, age, residence_since, registered, missing_docs, income, scenario)
        ("DEMO1", "Laishram Thoibi Devi", "F", 17, 1998, True, (), 0, "PRC eligible and registered"),
        ("DEMO2", "Ningthoujam Rajen Singh", "M", 45, 1990, True, (), 180000, "Income eligible and registered"),
        ("DEMO3", "Thokchom Linthoi Devi", "F", 17, 2001, False, (), 0, "Eligible, not registered on e-Seba"),
        ("DEMO4", "Haobam Naoba Singh", "M", 17, 1995, True, ("jamabandi_patta",), 0, "Document missing"),
        ("DEMO5", "Oinam Bijoy Singh", "M", 17, 2021, True, (), 0, "Not eligible (residence too recent)"),
    ]
    db.session.add(Family(family_id="FAMDEMO", head_citizen_id="DEMO2", address="Ward 5, Imphal West",
                          district="Imphal West"))
    db.session.flush()
    for (c_id, name, g, age, since, registered, missing, income, scenario), num in zip(demo, numbers):
        db.session.add(Citizen(citizen_id=c_id, family_id="FAMDEMO", name=name,
                               dob=date(year - age, 6, 15), gender=g,
                               relation="head" if c_id == "DEMO2" else ("son" if g == "M" else "daughter"),
                               whatsapp_no=num.strip(), residence_since=since, annual_income=income,
                               occupation="Shopkeeper" if income else "Student"))
        db.session.flush()
        if registered:
            db.session.add(EsebaRegistration(citizen_id=c_id, eseba_user_id=f"ESB-{c_id}"))
        add_docs(c_id, missing=missing)
        print(f"{c_id}  {num.strip():<15} {scenario}")

    # One expired income certificate to show the 'expired' path later
    db.session.add(ExistingCertificate(citizen_id="DEMO2", service_code="INC", certificate_no="INC-2024-0042",
                                       issued_at=date(year - 2, 4, 1), valid_till=date(year - 1, 3, 31)))
    db.session.commit()
    print(f"\nSeeded {Citizen.query.count()} citizens in {Family.query.count()} families.")


