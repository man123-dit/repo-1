"""The Citizen Services conversation.

  Hi ─┬─ registered ─────▶ Welcome + "Would you like to apply for a service?"
      └─ not registered ─▶ Register on WhatsApp: mobile OTP ▶ Aadhaar ▶ consent ▶ Aadhaar OTP
                           ▶ details from the Golden Record ▶ marital status ▶ email ▶ confirm
  Apply ▶ category (Revenue / Employment Exchange) ▶ service ▶ form (PRC, Income)
        or a link to the e-Seba portal (every other service)
  Submit ▶ thank-you + acknowledgement ▶ officer approves / returns / rejects ▶ WhatsApp update
"""
import re
import uuid

from flask import current_app

from ..extensions import db
from ..models import MessageLog
from ..services import otp as otp_svc, ws_sync
from . import applications as apps
from . import catalog
from .models import AssistApplication, AssistConversation, AssistMessage

GREETINGS = {"hi", "hello", "hey", "menu", "start", "namaste"}
YES_NO = [{"id": "APPLY_YES", "title": "Apply for a service"}, {"id": "TRACK", "title": "Track application"},
          {"id": "APPLY_NO", "title": "No, thanks"}]


# ---------------- messaging ----------------
def post(wa, kind, **payload):
    db.session.add(AssistMessage(wa_id=wa, direction="out", kind=kind, payload=payload))
    # Also record it in the shared message log, so it shows under "Recent messages" on the admin dashboard.
    shown = payload.get("text") or payload.get("title") or payload.get("filename") or ""
    msg_id = f"assist.{uuid.uuid4().hex[:12]}"
    db.session.add(MessageLog(direction="out", whatsapp_no=wa, provider_msg_id=msg_id,
                              event_type=f"assist_{kind}", payload={"request": {"text": shown}, "assist": True}))
    db.session.commit()
    ws_sync.sync_message(wa, "out", kind, payload, msg_id)


def text(wa, body):
    post(wa, "text", text=body)


def buttons(wa, body, items):
    post(wa, "buttons", text=body, buttons=items)


def _state(wa) -> AssistConversation:
    st = db.session.get(AssistConversation, wa)
    if not st:
        st = AssistConversation(wa_id=wa, state="START", context={})
        db.session.add(st)
        db.session.commit()
    return st


def _set(st, state, **ctx):
    st.state = state
    st.context = {**(st.context or {}), **ctx}
    db.session.commit()
    ws_sync.sync_session(st.wa_id, st.state, st.context)


def _otp_key(es):
    return f"assist:{es.manipur_citizen_id}"


# ---------------- entry point ----------------
def handle(wa: str, body: str, button_id: str | None):
    msg = (body or "").strip()
    low = msg.lower()
    st = _state(wa)
    es = apps.citizen_by_wa(wa)

    if low in GREETINGS and not button_id:
        return greet(wa, st, es)
    if es is None:
        return text(wa, "We could not find a record linked to this mobile number. Please register on the "
                        f"e-Seba portal: {catalog.PORTAL_URL}")
    if low in ("status", "track") or button_id == "TRACK":
        return show_status(wa, es)
    if button_id and button_id.startswith("UPD:"):
        return open_form(wa, st, button_id[4:], update=True)
    if button_id in ("APPLY_YES", "APPLY_MORE"):
        return show_categories(wa, st, es)
    if button_id == "APPLY_NO":
        _set(st, "IDLE")
        return text(wa, "Thank you for contacting e-Seba Manipur. Reply *Hi* at any time to apply for a service "
                        "or *STATUS* to track an application.")

    state = st.state or "START"
    if state.startswith("REG_"):
        return registration(wa, st, es, msg, button_id)
    if state == "CATEGORY" and button_id in ("CAT_REV", "CAT_EMP"):
        return show_services(wa, st, button_id)
    if state in ("SERVICE", "CATEGORY") and button_id in catalog.ALL_SERVICES:
        return choose_service(wa, st, es, button_id)
    if state == "FORM":
        return text(wa, "Please complete the application form above and tap *Submit*, or reply *MENU* to start again.")
    return greet(wa, st, es)


def _display_name(es) -> str:
    """Use the live staging citizen's name when ESEBA_API_ENABLED is on, else local es_citizen.full_name."""
    if es is None:
        return ""
    if current_app.config.get("ESEBA_API_ENABLED"):
        try:
            pl = apps._live_preload("DOM", citizen_id=es.manipur_citizen_id)
            name = ((pl or {}).get("personalDetail") or {}).get("applicantName")
            if name:
                return name
        except Exception:
            pass
    return es.full_name


def greet(wa, st, es):
    if es is None:
        return text(wa, "Welcome to e-Seba Manipur. We could not find a record linked to this mobile number. "
                        f"Please register on the e-Seba portal: {catalog.PORTAL_URL}")
    if apps.is_registered(es):
        _set(st, "MENU", citizen=es.manipur_citizen_id)
        return buttons(wa, f"Welcome, *{_display_name(es)}*, to e-Seba Manipur Citizen Services.\n\n"
                           "Would you like to apply for a service?", YES_NO)
    _set(st, "REG_OFFER", citizen=es.manipur_citizen_id)
    return buttons(wa, "Welcome to e-Seba Manipur Citizen Services.\n\nThis mobile number is not yet registered on "
                       "e-Seba. You can register here on WhatsApp in about two minutes, using your Aadhaar-linked "
                       "mobile number and Aadhaar for two-step verification.",
                   [{"id": "REG_START", "title": "Register now"}, {"id": "APPLY_NO", "title": "Not now"}])


# ---------------- registration ----------------
def registration(wa, st, es, msg, button_id):
    state, ctx = st.state, st.context or {}

    if state == "REG_OFFER":
        if button_id != "REG_START":
            return greet(wa, st, es)
        code = otp_svc.create(_otp_key(es))
        _set(st, "REG_MOBILE_OTP")
        return text(wa, f"*Step 1 of 2 · Mobile verification*\n\nAn OTP has been sent to your mobile number "
                        f"******{es.mobile_number[-4:]}.\n(Demo OTP: {code})\n\nPlease reply with the 6-digit OTP.")

    if state == "REG_MOBILE_OTP":
        result, left = otp_svc.verify(_otp_key(es), msg)
        if result != "ok":
            return _otp_failed(wa, st, result, left)
        _set(st, "REG_AADHAAR")
        return text(wa, "Mobile number verified.\n\n*Step 2 of 2 · Aadhaar verification*\n\nPlease enter your "
                        "12-digit Aadhaar number. It is used only for verification and is never shown in full.")

    if state == "REG_AADHAAR":
        digits = re.sub(r"\D", "", msg)
        if len(digits) != 12:
            return text(wa, "Please enter a valid 12-digit Aadhaar number.")
        if digits != apps.demo_aadhaar(es):
            return text(wa, "This Aadhaar number does not match the records for this mobile number. Please check "
                            "and enter it again.")
        _set(st, "REG_CONSENT", aadhaar_masked=apps.mask_aadhaar(digits))
        return buttons(wa, f"Aadhaar {apps.mask_aadhaar(digits)}\n\n*Consent*\nI voluntarily consent to use my Aadhaar "
                           "number for authentication with UIDAI to avail this service, as per the Aadhaar Act, 2016.",
                       [{"id": "REG_CONSENT_YES", "title": "I consent"}, {"id": "APPLY_NO", "title": "Cancel"}])

    if state == "REG_CONSENT":
        if button_id != "REG_CONSENT_YES":
            return text(wa, "Please tap *I consent* to continue, or *Cancel*.")
        code = otp_svc.create(_otp_key(es))
        _set(st, "REG_AADHAAR_OTP")
        return text(wa, f"An OTP has been sent to your Aadhaar-linked mobile number ******{es.mobile_number[-4:]}.\n"
                        f"(Demo OTP: {code})\n\nPlease reply with the 6-digit OTP.")

    if state == "REG_AADHAAR_OTP":
        result, left = otp_svc.verify(_otp_key(es), msg)
        if result != "ok":
            return _otp_failed(wa, st, result, left)
        p = apps.profile(es)
        _set(st, "REG_MARITAL")
        text(wa, "Aadhaar verified. We have filled in your details from the Golden Record:\n\n"
                 f"Name: *{p['name']}*\nDate of birth: {p['dob']}\nGender: {p['gender']}\n"
                 f"Father's name: {p['father']}\nMother's name: {p['mother']}\n"
                 f"Address: House No. {p['house_no']}, {p['locality']}, PO {p['po']}, PS {p['ps']}, "
                 f"{p['subdivision']}, {p['district']} – {p['pincode']}")
        return buttons(wa, "Please select your marital status.",
                       [{"id": "MS_Married", "title": "Married"}, {"id": "MS_Unmarried", "title": "Unmarried"},
                        {"id": "MS_Other", "title": "Other"}])

    if state == "REG_MARITAL":
        if not (button_id or "").startswith("MS_"):
            return text(wa, "Please select your marital status from the options above.")
        _set(st, "REG_EMAIL", marital=button_id[3:])
        return text(wa, "Please reply with your email address, or reply *SKIP*.")

    if state == "REG_EMAIL":
        email = msg if msg.lower() != "skip" else ""
        if email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            return text(wa, "That does not look like an email address. Please reply with your email, or *SKIP*.")
        _set(st, "REG_CONFIRM", email=email)
        return buttons(wa, f"*Please confirm your registration*\n\nName: {es.full_name}\nMobile: ******"
                           f"{es.mobile_number[-4:]}\nAadhaar: {ctx.get('aadhaar_masked')}\n"
                           f"Marital status: {ctx.get('marital')}\nEmail: {email or 'Not provided'}",
                       [{"id": "REG_CONFIRM", "title": "Confirm & register"}, {"id": "REG_START", "title": "Start again"}])

    if state == "REG_CONFIRM":
        if button_id == "REG_START":
            _set(st, "REG_OFFER")
            return registration(wa, st, es, "", "REG_START")
        if button_id != "REG_CONFIRM":
            return text(wa, "Please tap *Confirm & register* to complete your registration.")
        username = apps.register(es, ctx.get("marital"))
        _set(st, "MENU")
        return buttons(wa, f"Registration successful. Welcome to e-Seba Manipur, *{es.full_name}*.\n\nYour username is "
                           f"*{username}*. You can also log in to the e-Seba portal with your mobile number and OTP.\n\n"
                           "Would you like to apply for a service?", YES_NO)
    return greet(wa, st, es)


def _otp_failed(wa, st, result, left):
    if result == "invalid":
        return text(wa, f"The OTP is incorrect. {left} attempt(s) left.")
    _set(st, "REG_OFFER")
    return buttons(wa, "The OTP has expired or too many attempts were made. Please start the registration again.",
                   [{"id": "REG_START", "title": "Register now"}])


# ---------------- services ----------------
def show_categories(wa, st, es):
    if not apps.is_registered(es):
        return greet(wa, st, es)
    _set(st, "CATEGORY")
    post(wa, "list", text="Please select a department.", button="Departments",
         sections=[{"title": "Departments", "rows": catalog.CATEGORIES}])


def show_services(wa, st, cat):
    _set(st, "SERVICE", category=cat)
    rows = [{"id": s["id"], "title": s["title"],
             "description": s.get("note") or ("Apply on WhatsApp" if s["form"] else "Apply on the e-Seba portal")}
            for s in catalog.SERVICES[cat]]
    title = next(c["title"] for c in catalog.CATEGORIES if c["id"] == cat)
    post(wa, "list", text=f"*{title}*\nPlease select a service.", button="Services",
         sections=[{"title": title, "rows": rows}])


def choose_service(wa, st, es, sid):
    svc = catalog.ALL_SERVICES[sid]
    if not svc["form"]:
        _set(st, "MENU")
        return buttons(wa, f"*{svc['title']}* is available on the e-Seba Manipur portal. Please log in with your mobile "
                           f"number and OTP and choose Apply New Services:\n{catalog.PORTAL_URL}",
                       [{"id": "APPLY_MORE", "title": "Another service"}, {"id": "TRACK", "title": "Track application"}])
    reason = apps.check_can_apply(es, sid)
    if reason:
        _set(st, "MENU")
        return buttons(wa, reason, [{"id": "TRACK", "title": "Track application"},
                                    {"id": "APPLY_MORE", "title": "Another service"}])
    app = apps.new_draft(es, wa, sid)
    return open_form(wa, st, app.application_no)


def open_form(wa, st, app_no, update=False):
    app = db.session.get(AssistApplication, app_no)
    if not app or app.wa_id != wa:
        return text(wa, "We could not find that application.")
    if update and app.status != "returned":
        return text(wa, f"Application {app_no} is {apps.STATUS_LABELS[app.status].lower()} and cannot be edited now.")
    _set(st, "FORM", application_no=app_no)
    f = app.form or {}
    if update:
        intro = "Please update the highlighted items and tap *Resubmit*."
    elif f.get("eseba_asid"):
        step_txt = f" (currently at Step {f['eseba_step']})" if f.get("eseba_step") else ""
        ref_txt = f" *{f['eseba_application_no']}*" if f.get("eseba_application_no") else ""
        intro = f"Resuming your unfinished e-Seba application{ref_txt}{step_txt}. Please review, complete remaining fields, and tap *Submit*."
        if f.get("eseba_remarks"):
            intro += f"\n\n*Officer's remark:* {f['eseba_remarks']}"
    else:
        intro = ("Most details are filled in from your e-Seba profile. Please fill in the highlighted fields, check the "
                 "documents and tap *Submit*.")
    text(wa, f"*{catalog.ALL_SERVICES[app.service_code]['title']}* – application form\n{intro}")
    post(wa, "form", application_no=app_no, title=catalog.ALL_SERVICES[app.service_code]["title"])


def after_submit(app: AssistApplication, outcome: str):
    """Called when the form is submitted in the chat."""
    st = _state(app.wa_id)
    _set(st, "MENU")
    svc = catalog.ALL_SERVICES[app.service_code]["title"]
    f = app.form or {}
    shown_no = f.get("eseba_application_no") or app.application_no
    shown_office = f.get("eseba_office_name") or app.office
    progress = f.get("eseba_progress") or []
    progress_block = ""
    if progress:
        lines = [f"{'✓' if p.get('ok') else '•'} {p.get('step')}" for p in progress]
        progress_block = "\n\n*e-Seba API Progress*\n" + "\n".join(lines)
    if outcome == "resubmitted":
        text(app.wa_id, f"Thank you. Your updated application *{shown_no}* for {svc} has been resubmitted "
                        f"to {shown_office} and is under review.{progress_block}")
    else:
        text(app.wa_id, f"Thank you for your application. Your application number is *{shown_no}* "
                        f"({svc}).\n\nSent to: {shown_office}\nStatus: *{f.get('eseba_status') or 'Under review'}*"
                        f"{progress_block}\n\nReply *STATUS* anytime to check live updates.")
    post(app.wa_id, "document", link=f"/assist/files/ack/{app.ack_token}.pdf",
         filename=f"Acknowledgement_{app.application_no.replace('/', '_')}.pdf",
         text="Acknowledgement receipt")


def notify_returned(app: AssistApplication):
    labels = [catalog.DOC_LABELS.get(d, d) for d in (app.returned_docs or [])]
    fields = {"purpose": "Purpose", "serial_no": "Serial number in electoral roll", "income": "Annual income",
              "occupation": "Occupation", "birth_place": "Place of birth"}
    items = labels + [fields.get(f, f) for f in (app.returned_fields or [])]
    body = (f"Your application *{app.application_no}* needs an update before it can be processed.\n\n"
            f"Officer's remark: {app.officer_remark}")
    if items:
        body += "\n\nPlease update: " + "; ".join(items)
    buttons(app.wa_id, body, [{"id": f"UPD:{app.application_no}", "title": "Update application"}])


def notify_rejected(app: AssistApplication):
    buttons(app.wa_id, f"We regret that your application *{app.application_no}* has been rejected.\n\nReason: "
                       f"{app.officer_remark}\n\nYou may apply again with the correct details.",
            [{"id": "APPLY_MORE", "title": "Apply again"}])


def notify_issued(app: AssistApplication):
    svc = catalog.ALL_SERVICES[app.service_code]["title"]
    post(app.wa_id, "document", link=f"/assist/files/cert/{app.cert_token}.pdf",
         filename=f"{app.certificate_no.replace('/', '_')}.pdf",
         text=f"Your {svc} has been approved. Certificate number: *{app.certificate_no}* "
              f"(application {app.application_no}).")
    buttons(app.wa_id, "Is there anything else we can help you with?",
            [{"id": "APPLY_MORE", "title": "Apply for a service"}, {"id": "APPLY_NO", "title": "No, thanks"}])


def show_status(wa, es):
    from flask import current_app
    from ..services import eseba_client as eseba_api

    rows = (AssistApplication.query.filter(AssistApplication.citizen_id == es.manipur_citizen_id,
                                           AssistApplication.status != "draft")
            .order_by(AssistApplication.created_at.desc()).limit(5).all())
    if not rows:
        return buttons(wa, "You have no applications submitted on WhatsApp yet.",
                       [{"id": "APPLY_YES", "title": "Apply for a service"}])
    lines = []
    for a in rows:
        f = a.form or {}
        shown_no = f.get("eseba_application_no") or a.application_no
        label = apps.STATUS_LABELS[a.status]
        applicant_name = f.get("name") or ""
        extra = ""
        if current_app.config.get("ESEBA_API_ENABLED") and f.get("eseba_application_no"):
            try:
                norm = eseba_api.normalize_status_response(apps.check_remote_status(a))
                if norm:
                    label = norm["status"] or label
                    if norm.get("applicant_name"):
                        applicant_name = norm["applicant_name"]
                    if norm.get("notes"):
                        extra += f"\n   _{norm['notes']}_"
                    if norm.get("remarks"):
                        extra += f"\n   Remark: {norm['remarks']}"
            except eseba_api.EsebaApiError:
                pass
        if not extra and a.officer_remark:
            extra = f"\n   Remark: {a.officer_remark}"
        steps = f.get("eseba_progress") or []
        if steps:
            done_steps = f" ({sum(1 for s in steps if s.get('ok'))}/{len(steps)} steps)"
        elif f.get("eseba_step"):
            done_steps = f" (Step {f['eseba_step']})"
        else:
            done_steps = ""
        for_who = f" ({applicant_name})" if applicant_name else ""
        lines.append(f"• *{shown_no}* – {catalog.ALL_SERVICES[a.service_code]['title']}{for_who}: {label}{done_steps}{extra}")
    items = [{"id": f"UPD:{a.application_no}", "title": f"Update {a.application_no}"}
             for a in rows if a.status == "returned"][:2]
    return buttons(wa, "*Your applications*\n" + "\n".join(lines), items + [{"id": "APPLY_MORE", "title": "Apply for a service"}])
