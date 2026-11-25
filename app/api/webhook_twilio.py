"""Twilio WhatsApp webhooks: incoming messages and delivery statuses.

Set in the Twilio Console (Messaging > Try it out > WhatsApp Sandbox settings):
  When a message comes in:  https://<your-app>/webhook/twilio   (HTTP POST)
Delivery statuses are requested per message, so no status URL is needed in the Console.
"""
import base64
import hashlib
import hmac
import logging
from datetime import datetime, timedelta

from flask import Blueprint, Response, current_app, request

from ..bot.handler import handle_inbound
from ..extensions import db
from ..models import MessageLog, Notification

bp = Blueprint("webhook_twilio", __name__)
log = logging.getLogger("webhook-twilio")

EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


def _candidate_urls() -> list[str]:
    """URLs Twilio may have signed: the public base URL, and the request URL seen as https."""
    path = request.full_path.rstrip("?")
    base = current_app.config["PUBLIC_BASE_URL"]
    host = request.headers.get("X-Forwarded-Host") or request.host
    urls = [base + path, f"https://{host}{path}", request.url.replace("http://", "https://", 1)]
    return list(dict.fromkeys(urls + [u.rstrip("/") + "/" for u in urls]))


def _valid_signature() -> bool:
    """X-Twilio-Signature = Base64(HMAC-SHA1(auth token, full URL + sorted POST params))."""
    if not current_app.config["TWILIO_VERIFY_SIGNATURE"]:
        return True
    token = current_app.config["TWILIO_AUTH_TOKEN"].encode()
    received = request.headers.get("X-Twilio-Signature", "")
    params = "".join(f"{k}{v}" for k, v in sorted(request.form.items(multi=True)))
    for url in _candidate_urls():
        expected = base64.b64encode(hmac.new(token, (url + params).encode(), hashlib.sha1).digest()).decode()
        if token and hmac.compare_digest(expected, received):
            return True
    log.warning("Twilio signature mismatch. Tried URLs: %s. Check TWILIO_AUTH_TOKEN and the webhook URL "
                "saved in Twilio.", _candidate_urls())
    return False


def _number(address: str) -> str:
    """whatsapp:+919109681568 -> 919109681568 (the format stored for citizens)"""
    return (address or "").removeprefix("whatsapp:").lstrip("+")


def _button_from_reply(wa_id: str, text: str) -> str | None:
    """Map '1' / '2' or a button title such as 'Yes' to the id of the last buttons we sent."""
    since = datetime.utcnow() - timedelta(hours=24)
    last = (MessageLog.query
            .filter(MessageLog.direction == "out", MessageLog.whatsapp_no == wa_id,
                    MessageLog.event_type == "buttons", MessageLog.created_at >= since)
            .order_by(MessageLog.id.desc()).first())
    if not last:
        return None
    buttons = ((last.payload or {}).get("request") or {}).get("buttons") or []
    reply = (text or "").strip().strip("*").lower()
    if reply.isdigit() and 1 <= int(reply) <= len(buttons):
        return buttons[int(reply) - 1]["id"]
    for b in buttons:
        if reply == b["title"].lower():
            return b["id"]
    return None


@bp.post("/webhook/twilio")
def receive():
    if not _valid_signature():
        log.warning("Rejected Twilio webhook: bad signature")
        return "invalid signature", 403

    f = request.form
    msg_id = f.get("MessageSid")
    if msg_id and MessageLog.query.filter_by(provider_msg_id=msg_id, direction="in").first():
        return Response(EMPTY_TWIML, mimetype="text/xml")     # duplicate delivery

    wa_id = _number(f.get("From", ""))
    text = f.get("ButtonPayload") or f.get("Body", "")
    button_id = _button_from_reply(wa_id, text)

    db.session.add(MessageLog(direction="in", whatsapp_no=wa_id, provider_msg_id=msg_id,
                              event_type="button" if button_id else "text", payload=f.to_dict()))
    db.session.commit()

    handle_inbound(wa_id=wa_id, text=text, button_id=button_id)
    # Replies are sent through the REST API, so the TwiML response stays empty
    return Response(EMPTY_TWIML, mimetype="text/xml")


@bp.post("/webhook/twilio/status")
def status():
    if not _valid_signature():
        return "invalid signature", 403
    f = request.form
    sid, st = f.get("MessageSid"), f.get("MessageStatus")
    notif = Notification.query.filter_by(provider_msg_id=sid).first()
    if notif:
        notif.status = st
    db.session.add(MessageLog(direction="in", whatsapp_no=_number(f.get("To", "")),
                              provider_msg_id=sid, event_type="status", payload=f.to_dict()))
    db.session.commit()
    if st in ("failed", "undelivered"):
        log.error("Delivery failed: code %s %s", f.get("ErrorCode"), f.get("ErrorMessage", ""))
    return "", 204
