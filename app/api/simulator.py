"""WhatsApp-style demo page (/simulator).

The page plays the citizen's phone: it shows every message the bot sends to the selected demo
citizen and posts the citizen's replies (typed text or tapped buttons) into the same bot logic
that serves WhatsApp. With CHANNEL=simulator nothing is sent outside the server.
"""
import uuid

from flask import Blueprint, current_app, jsonify, render_template, request

from ..bot.handler import handle_inbound
from ..bot.state_machine import start_journey
from ..extensions import db
from ..models import Citizen, EligibilityResult, MessageLog
from ..rules import engine
from .dashboard import inbound_text as _inbound_text, login_required

bp = Blueprint("simulator", __name__)

SCENARIOS = {
    "DEMO1": "PRC – eligible and registered",
    "DEMO2": "Income – eligible, officer approval",
    "DEMO3": "Eligible, not registered on e-Seba",
    "DEMO4": "Eligible, document missing",
    "DEMO5": "Not eligible – no message",
}


def _demo_citizens():
    rows = (Citizen.query.filter(Citizen.citizen_id.in_(list(SCENARIOS)))
            .order_by(Citizen.citizen_id).all())
    return [{"id": c.citizen_id, "name": c.name, "wa": c.whatsapp_no,
             "scenario": SCENARIOS.get(c.citizen_id, "")} for c in rows]


@bp.get("/simulator")
@login_required
def page():
    return render_template("simulator.html", citizens=_demo_citizens(),
                           channel=current_app.config["CHANNEL"])


@bp.get("/simulator/messages")
@login_required
def messages():
    wa = request.args.get("wa", "")
    after = int(request.args.get("after", 0) or 0)
    rows = (MessageLog.query.filter(MessageLog.whatsapp_no == wa, MessageLog.id > after,
                                    MessageLog.event_type != "status")
            .order_by(MessageLog.id).limit(200).all())
    out = []
    for r in rows:
        p = r.payload or {}
        item = {"id": r.id, "dir": r.direction, "at": r.created_at.strftime("%H:%M")}
        if r.direction == "out":
            req = p.get("request") or {}
            item.update(kind=r.event_type,
                        text=req.get("text") or req.get("body") or req.get("caption") or "",
                        buttons=req.get("buttons") or [],
                        link=req.get("link"), filename=req.get("filename"))
            if r.event_type == "template" and req.get("name") == "hello_world":
                item["text"] = "Hello from the e-Seba proactive service delivery PoC."
        else:
            item.update(kind="text", text=_inbound_text(p))
        out.append(item)
    return jsonify(out)


@bp.post("/simulator/send")
@login_required
def send_reply():
    """The citizen types a message or taps a button."""
    data = request.get_json(force=True)
    wa, text, button_id = data.get("wa", ""), (data.get("text") or "").strip(), data.get("button_id")
    if not wa or not (text or button_id):
        return jsonify({"ok": False}), 400
    db.session.add(MessageLog(direction="in", whatsapp_no=wa, provider_msg_id=f"simin.{uuid.uuid4().hex[:12]}",
                              event_type="button" if button_id else "text",
                              payload={"source": "simulator", "text": text, "button_id": button_id}))
    db.session.commit()
    handle_inbound(wa_id=wa, text=text, button_id=button_id)
    return jsonify({"ok": True})


@bp.post("/simulator/notify")
@login_required
def notify():
    """Government side: evaluate this citizen now and send the proactive notice."""
    cid = request.get_json(force=True).get("citizen_id")
    c = db.session.get(Citizen, cid)
    if not c:
        return jsonify({"ok": False, "msg": "Unknown citizen"}), 404
    run = engine.run(["PRC", "INC"], citizen_ids=[cid], trigger="simulator")
    results = []
    for r in EligibilityResult.query.filter_by(run_id=run["run_id"], citizen_id=cid):
        res = start_journey(c, r.service_code, r.outcome, r.missing_docs)
        results.append(f"{r.service_code}: {r.outcome.replace('_', ' ')} ({res['status'].replace('_', ' ')})")
    return jsonify({"ok": True, "msg": " · ".join(results)})


@bp.post("/simulator/clear")
@login_required
def clear():
    """Clear the chat history of one demo number (does not touch applications or certificates)."""
    wa = request.get_json(force=True).get("wa", "")
    MessageLog.query.filter_by(whatsapp_no=wa).delete()
    db.session.commit()
    return jsonify({"ok": True})
