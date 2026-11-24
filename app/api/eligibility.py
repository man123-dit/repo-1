"""Rule engine and notification APIs (layer 5)."""
from flask import Blueprint, jsonify, request

from ..bot.state_machine import start_journey
from ..extensions import db
from ..models import Citizen, EligibilityResult
from ..rules import engine
from .admin import require_key

bp = Blueprint("eligibility", __name__, url_prefix="/api")


@bp.post("/eligibility/run")
@require_key
def run_rules():
    """Body (optional): {"services": ["PRC", "INC"], "citizen_ids": ["DEMO1"]}"""
    data = request.get_json(silent=True) or {}
    return jsonify(engine.run(data.get("services", ["PRC", "INC"]), data.get("citizen_ids")))


def _latest_run_id():
    last = EligibilityResult.query.filter_by(trigger="scheduled").order_by(EligibilityResult.id.desc()).first()
    return last.run_id if last else None


@bp.get("/eligibility/results")
@require_key
def results():
    """Query: ?service=PRC&outcome=eligible  (latest scheduled run)"""
    q = EligibilityResult.query.filter_by(run_id=_latest_run_id())
    if request.args.get("service"):
        q = q.filter_by(service_code=request.args["service"])
    if request.args.get("outcome"):
        q = q.filter_by(outcome=request.args["outcome"])
    rows = []
    for r in q.all():
        c = db.session.get(Citizen, r.citizen_id)
        rows.append({"citizen_id": r.citizen_id, "name": c.name, "whatsapp": c.whatsapp_no,
                     "service": r.service_code, "outcome": r.outcome,
                     "missing_docs": r.missing_docs, "reasons": r.reasons})
    return jsonify(rows)


@bp.post("/notify/whatsapp")
@require_key
def notify():
    """Start the journey matching each citizen's outcome in the latest run.
    Body (optional): {"service": "PRC", "outcome": "eligible", "citizen_ids": ["DEMO1"]}"""
    data = request.get_json(silent=True) or {}
    q = EligibilityResult.query.filter_by(run_id=_latest_run_id())
    if data.get("service"):
        q = q.filter_by(service_code=data["service"])
    if data.get("outcome"):
        q = q.filter_by(outcome=data["outcome"])
    if data.get("citizen_ids"):
        q = q.filter(EligibilityResult.citizen_id.in_(data["citizen_ids"]))
    report = []
    for r in q.all():
        c = db.session.get(Citizen, r.citizen_id)
        res = start_journey(c, r.service_code, r.outcome, r.missing_docs)
        if res["status"] != "skipped_no_whatsapp":
            report.append({**res, "service": r.service_code})
    return jsonify({"notified": [x for x in report if x["status"] == "sent"],
                    "skipped": [x for x in report if x["status"] != "sent"]})
