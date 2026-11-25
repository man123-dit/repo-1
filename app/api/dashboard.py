"""Admin page for the demo: run eligibility, notify citizens, see messages, reset data.
Open /admin and enter the API_KEY from the environment once (kept in the browser session)."""
from functools import wraps

from flask import (Blueprint, current_app, redirect, render_template, request, session, url_for)

from ..bot.messaging import send
from ..bot.state_machine import start_journey
from ..extensions import db
from ..models import Citizen, ConversationState, EligibilityResult, MessageLog
from ..rules import engine
from ..seed import seed

bp = Blueprint("dashboard", __name__)


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("dashboard.login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        if request.form.get("key") == current_app.config["API_KEY"]:
            session["admin"] = True
            return redirect(request.args.get("next") or url_for("dashboard.admin"))
        error = "Wrong key"
    return render_template("login.html", title="Login", error=error)


def inbound_text(p: dict) -> str:
    """Text of an incoming message, whichever channel logged it."""
    if p.get("source") == "simulator":
        return p.get("text", "")
    if "Body" in p:                                            # Twilio
        return p.get("Body", "")
    if p.get("text"):                                          # Meta text
        return p["text"].get("body", "")
    reply = (p.get("interactive") or {}).get("button_reply") or (p.get("interactive") or {}).get("list_reply")
    if reply:
        return reply.get("title", "")
    return (p.get("button") or {}).get("text", "")


def _latest_run():
    last = EligibilityResult.query.filter_by(trigger="scheduled").order_by(EligibilityResult.id.desc()).first()
    return last.run_id if last else None


@bp.get("/admin")
@login_required
def admin():
    run_id = _latest_run()
    counts = {}
    if run_id:
        for r in EligibilityResult.query.filter_by(run_id=run_id):
            counts.setdefault(r.service_code, {}).setdefault(r.outcome, 0)
            counts[r.service_code][r.outcome] += 1

    demo = []
    for c in Citizen.query.filter(Citizen.whatsapp_no.isnot(None)).order_by(Citizen.citizen_id):
        res = {s: engine.latest_result(c.citizen_id, s) for s in ("PRC", "INC")}
        st = db.session.get(ConversationState, c.whatsapp_no)
        demo.append({"c": c, "prc": res["PRC"].outcome if res["PRC"] else "-",
                     "inc": res["INC"].outcome if res["INC"] else "-",
                     "state": st.state if st else "-"})

    msgs = []
    for m in MessageLog.query.filter(MessageLog.event_type != "status").order_by(MessageLog.id.desc()).limit(25):
        p = m.payload or {}
        if m.direction == "out":
            req = p.get("request", {})
            text = req.get("text") or req.get("body") or req.get("caption") or req.get("name")
            err = (p.get("response") or {}).get("error")
            if err:
                text = f"ERROR {err.get('code')}: {err.get('message')}"
        else:
            text = inbound_text(p) or m.event_type
        msgs.append({"at": m.created_at.strftime("%H:%M:%S"), "dir": m.direction, "wa": m.whatsapp_no,
                     "type": m.event_type, "text": (text or "")[:160]})

    return render_template("admin.html", title="Admin", counts=counts, demo=demo, msgs=msgs,
                           channel=current_app.config["CHANNEL"], run_id=run_id,
                           flash=request.args.get("msg"))


@bp.post("/admin/run")
@login_required
def admin_run():
    r = engine.run(["PRC", "INC"])
    return redirect(url_for("dashboard.admin", msg=f"Eligibility run {r['run_id']} completed"))


@bp.post("/admin/notify/<citizen_id>")
@login_required
def admin_notify(citizen_id):
    c = db.session.get(Citizen, citizen_id)
    run_id = _latest_run()
    if not run_id:
        return redirect(url_for("dashboard.admin", msg="Run eligibility first"))
    sent = []
    for r in EligibilityResult.query.filter_by(run_id=run_id, citizen_id=citizen_id):
        res = start_journey(c, r.service_code, r.outcome, r.missing_docs)
        sent.append(f"{r.service_code}: {res['status']}")
    return redirect(url_for("dashboard.admin", msg=f"{c.name} – " + ", ".join(sent)))


@bp.post("/admin/test")
@login_required
def admin_test():
    to = request.form.get("to", "").strip().replace("+", "").replace(" ", "")
    res = send(to, "template", name="hello_world", language="en_US")
    err = res.get("error")
    msg = f"Test message sent to {to}" if not err else f"{current_app.config['CHANNEL'].title()} error {err.get('code')}: {err.get('message')}"
    return redirect(url_for("dashboard.admin", msg=msg))


@bp.post("/admin/reset")
@login_required
def admin_reset():
    seed()
    return redirect(url_for("dashboard.admin", msg="Demo data reset"))


@bp.post("/admin/register-number")
@login_required
def admin_register_number():
    """One-time Cloud API registration of the business (test) number: fixes Meta error 133010.
    The 6-digit PIN becomes the number's two-step verification PIN; note it down."""
    import requests
    cfg = current_app.config
    pin = request.form.get("pin", "").strip()
    if not (pin.isdigit() and len(pin) == 6):
        return redirect(url_for("dashboard.admin", msg="PIN must be exactly 6 digits"))
    url = f"https://graph.facebook.com/{cfg['GRAPH_API_VERSION']}/{cfg['META_PHONE_NUMBER_ID']}/register"
    r = requests.post(url, json={"messaging_product": "whatsapp", "pin": pin},
                      headers={"Authorization": f"Bearer {cfg['META_ACCESS_TOKEN']}"}, timeout=20)
    data = r.json() if r.content else {}
    if data.get("success"):
        msg = "Phone number registered on Cloud API. Now use Send test."
    else:
        err = data.get("error", {})
        msg = f"Register failed – Meta error {err.get('code')}: {err.get('message')}"
    return redirect(url_for("dashboard.admin", msg=msg))


def _graph(method: str, path: str, **kwargs) -> dict:
    import requests
    cfg = current_app.config
    url = f"https://graph.facebook.com/{cfg['GRAPH_API_VERSION']}/{path}"
    try:
        r = requests.request(method, url, headers={"Authorization": f"Bearer {cfg['META_ACCESS_TOKEN']}"},
                             timeout=20, **kwargs)
        return r.json() if r.content else {"status_code": r.status_code}
    except Exception as e:  # network errors shown on the page
        return {"error": {"message": str(e)}}


@bp.get("/admin/diagnose")
@login_required
def admin_diagnose():
    """Checks Meta from the server: phone number status, webhook subscription, recent delivery statuses."""
    cfg = current_app.config
    checks = {
        "phone_number": _graph("GET", cfg["META_PHONE_NUMBER_ID"], params={
            "fields": "display_phone_number,verified_name,code_verification_status,name_status,"
                      "quality_rating,platform_type,status"}),
        "subscribed_apps (must list your app)": _graph("GET", f"{cfg['META_WABA_ID']}/subscribed_apps"),
    }
    statuses = []
    for m in MessageLog.query.filter_by(event_type="status").order_by(MessageLog.id.desc()).limit(10):
        p = m.payload or {}
        statuses.append({"at": m.created_at.strftime("%H:%M:%S"), "to": m.whatsapp_no, "status": p.get("status"),
                         "errors": p.get("errors")})
    inbound = MessageLog.query.filter(MessageLog.direction == "in", MessageLog.event_type != "status").count()
    return render_template("diagnose.html", title="Diagnose", checks=checks, statuses=statuses, inbound=inbound,
                           flash=request.args.get("msg"))


@bp.post("/admin/subscribe-app")
@login_required
def admin_subscribe_app():
    """Subscribes this app to the WhatsApp Business Account so Meta sends its webhooks here."""
    data = _graph("POST", f"{current_app.config['META_WABA_ID']}/subscribed_apps")
    msg = "App subscribed to the WhatsApp account" if data.get("success") else f"Subscribe failed: {data.get('error')}"
    return redirect(url_for("dashboard.admin_diagnose", msg=msg))
