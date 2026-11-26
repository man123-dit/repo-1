"""Synthetic PoC data: about 1,000 residents in the e-Seba schema tables (see eseba_seed.py), plus
five demo citizens (one per scenario) linked to the WhatsApp numbers in DEMO_NUMBERS.
Used by scripts/seed_dummy_data.py, scripts/init_db.py and the admin page's Reset button."""
import json
import os
import random
from datetime import date, datetime

from . import eseba_seed
from .extensions import db
from .ingestion import eseba_sync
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

    now_ = datetime.utcnow()
    db.session.add_all([
        SourceRegistry(source_id="es_citizen", service_code="ALL", source_name="e-Seba citizen and household",
                       source_type="registry", last_loaded_at=now_),
        SourceRegistry(source_id="gr_residence", service_code="PRC", source_name="Golden Record (residence)",
                       source_type="golden", last_loaded_at=now_),
        SourceRegistry(source_id="es_income_detail", service_code="INC", source_name="e-Seba income_detail",
                       source_type="service", last_loaded_at=now_),
        SourceRegistry(source_id="es_attachment", service_code="ALL", source_name="e-Seba attachment",
                       source_type="document", last_loaded_at=now_),
        SourceRegistry(source_id="es_certificate_issued", service_code="ALL", source_name="e-Seba certificate_issued",
                       source_type="service", last_loaded_at=now_),
    ])
    db.session.commit()

    # About 1,000 synthetic residents in the e-Seba schema tables, plus DEMO1 to DEMO5
    given = [n.strip() for n in (os.getenv("DEMO_NUMBERS") or "").split(",")]
    default = DEMO_DEFAULT.split(",")
    numbers = [given[i] if i < len(given) and given[i] else default[i] for i in range(len(default))]
    subs = eseba_seed.build_masters()
    made = eseba_seed.build_population(subs, numbers)
    print(f"e-Seba source tables: {made}")

    # Data ingestion: build the working citizen view from the source tables
    loaded = eseba_sync.sync({f"DEMO{i + 1}": n for i, n in enumerate(numbers)})
    for i, n in enumerate(numbers):
        print(f"DEMO{i + 1}  {n}")
    print(f"Ingested: {loaded}")
    print(f"\nSeeded {Citizen.query.count()} citizens in {Family.query.count()} families.")


