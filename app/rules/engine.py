"""Rule engine (layer 3).

For each citizen and service it returns exactly one outcome, checked in this order:
  1. not_eligible      a substantive rule fails                       -> no message
  2. document_missing  rules pass, a mandatory document is missing    -> Journey 3
  3. not_registered    rules and documents pass, no e-Seba account    -> Journey 2
  4. eligible          everything passes                              -> Journey 1
"""
import uuid
from datetime import date

from ..extensions import db
from ..models import (Citizen, CitizenDocument, EligibilityResult, EligibilityRule, EsebaRegistration,
                      ExistingCertificate, Family, ServiceDocument)

OPS = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a is not None and a > b,
    ">=": lambda a, b: a is not None and a >= b,
    "<": lambda a, b: a is not None and a < b,
    "<=": lambda a, b: a is not None and a <= b,
    "between": lambda a, b: a is not None and b[0] <= a <= b[1],
    "in": lambda a, b: a in b,
    "is_null": lambda a, b: (a is None) == bool(b),
}

DOC_LABELS = {
    "photo": "Passport-size photo",
    "voter_id": "Voter ID",
    "id_proof": "Proof of identity",
    "jamabandi_patta": "Jamabandi or Patta",
    "income_proof": "Income proof (salary slip, pension book or Lambu-verified certificate)",
}


def build_facts(c: Citizen) -> dict:
    """Derived fields the rules use. Add new facts here when a new service needs them."""
    today = date.today()
    age = today.year - c.dob.year - ((today.month, today.day) < (c.dob.month, c.dob.day)) if c.dob else None
    family = db.session.get(Family, c.family_id) if c.family_id else None
    head = db.session.get(Citizen, family.head_citizen_id) if family and family.head_citizen_id else None

    def valid_cert(service):
        return ExistingCertificate.query.filter(
            ExistingCertificate.citizen_id == c.citizen_id,
            ExistingCertificate.service_code == service,
            (ExistingCertificate.valid_till.is_(None)) | (ExistingCertificate.valid_till >= today),
        ).first() is not None

    return {
        "age": age,
        "relation": c.relation,
        "years_of_residence": today.year - c.residence_since if c.residence_since else None,
        "family_income": (head.annual_income if head else c.annual_income) or 0,
        "has_valid_prc": valid_cert("PRC"),
        "has_valid_income_cert": valid_cert("INC"),
        "registered": db.session.get(EsebaRegistration, c.citizen_id) is not None,
        "docs": {d.doc_type: d.status for d in CitizenDocument.query.filter_by(citizen_id=c.citizen_id)},
    }


def _check(node: dict, facts: dict, reasons: list) -> bool:
    if "all" in node:
        return all([_check(n, facts, reasons) for n in node["all"]])
    if "any" in node:
        return any([_check(n, facts, reasons) for n in node["any"]])
    ok = OPS[node["op"]](facts.get(node["field"]), node["value"])
    reasons.append({"rule": node.get("message", node["field"]), "passed": ok})
    return ok


def evaluate(citizen: Citizen, service_code: str) -> dict:
    facts = build_facts(citizen)
    rule = EligibilityRule.query.filter_by(service_code=service_code).first()
    reasons: list = []
    if rule is None or not _check(rule.rule_json, facts, reasons):
        return {"outcome": "not_eligible", "reasons": reasons, "missing_docs": []}

    missing = []
    for sd in ServiceDocument.query.filter_by(service_code=service_code, mandatory=True):
        if sd.min_age and (facts["age"] or 0) < sd.min_age:
            continue
        if facts["docs"].get(sd.doc_type) != "available":
            missing.append(sd.doc_type)
    if missing:
        return {"outcome": "document_missing", "reasons": reasons, "missing_docs": missing}
    if not facts["registered"]:
        return {"outcome": "not_registered", "reasons": reasons, "missing_docs": []}
    return {"outcome": "eligible", "reasons": reasons, "missing_docs": []}


def run(service_codes: list[str], citizen_ids: list[str] | None = None, trigger: str = "scheduled") -> dict:
    """Evaluate citizens for services, store results and return counts per outcome."""
    run_id = f"RUN-{uuid.uuid4().hex[:8]}"
    q = Citizen.query
    if citizen_ids:
        q = q.filter(Citizen.citizen_id.in_(citizen_ids))
    counts: dict = {}
    for svc in service_codes:
        counts[svc] = {"eligible": 0, "not_registered": 0, "document_missing": 0, "not_eligible": 0}
        for c in q.all():
            r = evaluate(c, svc)
            counts[svc][r["outcome"]] += 1
            db.session.add(EligibilityResult(run_id=run_id, citizen_id=c.citizen_id, service_code=svc,
                                             outcome=r["outcome"], reasons=r["reasons"],
                                             missing_docs=r["missing_docs"], trigger=trigger))
    db.session.commit()
    return {"run_id": run_id, "counts": counts}


def latest_result(citizen_id: str, service_code: str) -> EligibilityResult | None:
    return (EligibilityResult.query.filter_by(citizen_id=citizen_id, service_code=service_code)
            .order_by(EligibilityResult.id.desc()).first())
