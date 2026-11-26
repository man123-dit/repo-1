"""Admin Data page (/admin/data): what the client sees of the data behind the bot.

  Overview      source tables, ingestion, and the eligibility outcome of every resident
  Citizens      the ingested citizen view with filters, outcomes and reasons; CSV export
  Source tables the e-Seba schema tables (es_*) row by row
  Rules         eligibility rules and mandatory documents per service
"""
import csv
import io
from datetime import date

from flask import Blueprint, Response, redirect, render_template, request, url_for

from ..eseba_models import SOURCE_TABLES, EsCitizen
from ..extensions import db
from ..ingestion import eseba_sync
from ..models import (Citizen, EligibilityResult, EligibilityRule, Family, IngestionRun, Service,
                      ServiceDocument)
from ..rules import engine
from ..rules.engine import DOC_LABELS
from .dashboard import login_required

bp = Blueprint("data", __name__)

SERVICES = ["PRC", "INC"]
OUTCOMES = ["eligible", "not_registered", "document_missing", "not_eligible"]
OUTCOME_LABELS = {"eligible": "Eligible", "not_registered": "Not registered",
                  "document_missing": "Document missing", "not_eligible": "Not eligible"}
PAGE = 25


def _latest_full_run() -> str | None:
    last = (EligibilityResult.query.filter_by(trigger="scheduled")
            .order_by(EligibilityResult.id.desc()).first())
    return last.run_id if last else None


def _outcomes(run_id) -> dict:
    out = {}
    if run_id:
        for r in EligibilityResult.query.filter_by(run_id=run_id):
            out[(r.citizen_id, r.service_code)] = r
    # Later event-driven results (registration, document update, simulator) override the batch run
    first = EligibilityResult.query.filter_by(run_id=run_id).order_by(EligibilityResult.id).first() if run_id else None
    if first:
        for r in EligibilityResult.query.filter(EligibilityResult.id > first.id,
                                                EligibilityResult.run_id != run_id).order_by(EligibilityResult.id):
            out[(r.citizen_id, r.service_code)] = r
    return out


def _rows(args):
    """The citizen view with facts and outcomes, filtered as on the page."""
    run_id = _latest_full_run()
    results = _outcomes(run_id)
    cache = engine.build_cache()
    families = cache["families"]
    mobiles = {c.manipur_citizen_id: c.mobile_number for c in EsCitizen.query.with_entities(
        EsCitizen.manipur_citizen_id, EsCitizen.mobile_number)}
    svc, outcome = args.get("svc", ""), args.get("outcome", "")
    district, reg, q = args.get("district", ""), args.get("reg", ""), (args.get("q") or "").strip().lower()

    rows = []
    for c in sorted(cache["citizens"].values(), key=lambda x: x.citizen_id):
        f = engine.build_facts(c, cache)
        fam = families.get(c.family_id)
        res = {s: results.get((c.citizen_id, s)) for s in SERVICES}
        row = {
            "id": c.citizen_id, "name": c.name, "gender": c.gender, "age": f["age"], "relation": c.relation,
            "district": fam.district if fam else "", "address": fam.address if fam else "",
            "mobile": "******" + (mobiles.get(c.citizen_id) or "")[-4:],
            "since": c.residence_since, "years": f["years_of_residence"], "occupation": c.occupation or "",
            "income": f["family_income"], "registered": f["registered"],
            # Only documents a service actually needs from this citizen (from the latest outcome)
            "missing": sorted({d for s in SERVICES if res[s] for d in (res[s].missing_docs or [])}),
            "prc_valid": f["has_valid_prc"], "inc_valid": f["has_valid_income_cert"],
            "PRC": res["PRC"].outcome if res["PRC"] else None, "INC": res["INC"].outcome if res["INC"] else None,
            "reasons": {s: (res[s].reasons if res[s] else []) for s in SERVICES},
            "missing_for": {s: (res[s].missing_docs if res[s] else []) for s in SERVICES},
            "demo": c.citizen_id.startswith("DEMO"),
        }
        if q and q not in row["name"].lower() and q not in row["id"].lower():
            continue
        if district and row["district"] != district:
            continue
        if reg and row["registered"] != (reg == "yes"):
            continue
        if outcome:
            services = [svc] if svc else SERVICES
            if not any(row[s] == outcome for s in services):
                continue
        rows.append(row)
    return rows, run_id


@bp.get("/admin/data")
@login_required
def page():
    tab = request.args.get("tab", "overview")
    run_id = _latest_full_run()
    ctx = {"tab": tab, "run_id": run_id, "flash": request.args.get("msg"), "OUTCOMES": OUTCOMES,
           "OUTCOME_LABELS": OUTCOME_LABELS, "SERVICES": SERVICES, "labels": DOC_LABELS,
           "service_names": {s.service_code: s.name for s in Service.query}}

    if tab == "overview":
        counts = {s: {o: 0 for o in OUTCOMES} for s in SERVICES}
        for (cid, s), r in _outcomes(run_id).items():
            if s in counts and r.outcome in counts[s]:
                counts[s][r.outcome] += 1
        tables = [{"name": n, "eseba": e, "rows": m.query.count()} for n, m, e in SOURCE_TABLES]
        last = IngestionRun.query.order_by(IngestionRun.run_id.desc()).first()
        ingest = (IngestionRun.query.filter(IngestionRun.started_at == last.started_at).all() if last else [])
        total = Citizen.query.count()
        registered = len(engine.build_cache()["registered"])
        ctx.update(counts=counts, tables=tables, ingest=ingest, total=total, registered=registered,
                   families=Family.query.count(),
                   run_at=EligibilityResult.query.filter_by(run_id=run_id).first().run_at if run_id else None)

    elif tab == "citizens":
        rows, _ = _rows(request.args)
        page_no = max(1, int(request.args.get("page", 1) or 1))
        pages = max(1, (len(rows) + PAGE - 1) // PAGE)
        page_no = min(page_no, pages)
        ctx.update(rows=rows[(page_no - 1) * PAGE: page_no * PAGE], total=len(rows), page=page_no, pages=pages,
                   districts=sorted({f.district for f in Family.query if f.district}), args=request.args)

    elif tab == "tables":
        name = request.args.get("table", "es_citizen")
        model = next((m for n, m, e in SOURCE_TABLES if n == name), SOURCE_TABLES[5][1])
        cols = [c.name for c in model.__table__.columns]
        pk = list(model.__table__.primary_key.columns)[0]
        page_no = max(1, int(request.args.get("page", 1) or 1))
        total = model.query.count()
        recs = model.query.order_by(pk).offset((page_no - 1) * PAGE).limit(PAGE).all()
        data = []
        for r in recs:
            vals = []
            for col in cols:
                v = getattr(r, col)
                if col in ("mobile_number",) and v:
                    v = "******" + str(v)[-4:]
                if col == "password_hash" and v:
                    v = "••••"
                vals.append("" if v is None else v)
            data.append(vals)
        ctx.update(table=name, tables=SOURCE_TABLES, cols=cols, data=data, total=total, page=page_no,
                   pages=max(1, (total + PAGE - 1) // PAGE))

    elif tab == "rules":
        ctx.update(rules={r.service_code: r.rule_json for r in EligibilityRule.query},
                   docs={s: ServiceDocument.query.filter_by(service_code=s).all() for s in SERVICES})

    return render_template("data.html", title="Data", **ctx)


@bp.post("/admin/data/run")
@login_required
def run():
    r = engine.run(SERVICES)
    total = sum(r["counts"]["PRC"].values())
    return redirect(url_for("data.page", tab=request.form.get("tab", "overview"),
                            msg=f"Eligibility run {r['run_id']} completed for {total} residents and both services"))


@bp.post("/admin/data/ingest")
@login_required
def ingest():
    demo = {c.citizen_id: c.whatsapp_no for c in Citizen.query.filter(Citizen.citizen_id.like("DEMO%"))}
    loaded = eseba_sync.sync(demo)
    return redirect(url_for("data.page", tab="overview",
                            msg=f"Ingested {loaded['citizens']} citizens and {loaded['documents']} document records "
                                f"from the e-Seba tables. Run eligibility again to refresh the outcomes."))


@bp.get("/admin/data/export.csv")
@login_required
def export():
    rows, run_id = _rows(request.args)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["citizen_id", "name", "gender", "age", "relationship", "district", "resident_since",
                "years_of_residence", "occupation", "family_income", "registered_on_eseba", "documents_missing",
                "valid_prc", "valid_income_certificate", "PRC_outcome", "INC_outcome"])
    for r in rows:
        w.writerow([r["id"], r["name"], r["gender"], r["age"], r["relation"], r["district"], r["since"], r["years"],
                    r["occupation"], r["income"], "Yes" if r["registered"] else "No", "; ".join(r["missing"]),
                    "Yes" if r["prc_valid"] else "No", "Yes" if r["inc_valid"] else "No",
                    r["PRC"] or "", r["INC"] or ""])
    name = f"eseba_eligibility_{run_id or 'no_run'}_{date.today():%Y%m%d}.csv"
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})
