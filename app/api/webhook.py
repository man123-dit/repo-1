"""WhatsApp webhook: GET = Meta verification, POST = incoming messages and delivery statuses."""
import hashlib
import hmac
import logging

from flask import Blueprint, current_app, request

from ..bot.handler import handle_inbound
from ..extensions import db
from ..models import MessageLog, Notification

bp = Blueprint("webhook", __name__)
log = logging.getLogger("webhook")


@bp.get("/webhook/whatsapp")
def verify():
    """Meta calls this once when you save the Callback URL and Verify token in the App Dashboard."""
    if (request.args.get("hub.mode") == "subscribe"
            and request.args.get("hub.verify_token") == current_app.config["META_VERIFY_TOKEN"]):
        return request.args.get("hub.challenge", ""), 200
    return "forbidden", 403


def _valid_signature() -> bool:
    if not current_app.config["VERIFY_SIGNATURE"]:
        return True
    secret = current_app.config["META_APP_SECRET"].encode()
    received = request.headers.get("X-Hub-Signature-256", "").removeprefix("sha256=")
    expected = hmac.new(secret, request.get_data(), hashlib.sha256).hexdigest()
    return bool(secret) and hmac.compare_digest(received, expected)


@bp.post("/webhook/whatsapp")
def receive():
    if not _valid_signature():
        log.warning("Rejected webhook: bad signature")
        return "invalid signature", 401

    body = request.get_json(silent=True) or {}
    for entry in body.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
            value = change.get("value", {})
            for msg in value.get("messages", []):
                _process_message(msg)
            for status in value.get("statuses", []):
                _process_status(status)
    # Always answer 200 quickly, otherwise Meta retries the same event
    return "ok", 200


def _process_message(msg: dict):
    msg_id = msg.get("id")
    # Meta can deliver the same event more than once: skip duplicates
    if msg_id and MessageLog.query.filter_by(provider_msg_id=msg_id, direction="in").first():
        return

    wa_id = msg.get("from")
    mtype = msg.get("type")
    text, button_id = "", None
    if mtype == "text":
        text = msg["text"]["body"]
    elif mtype == "interactive":
        reply = msg["interactive"].get("button_reply") or msg["interactive"].get("list_reply") or {}
        button_id, text = reply.get("id"), reply.get("title", "")
    elif mtype == "button":                       # quick-reply button on a template message
        button_id, text = msg["button"].get("payload"), msg["button"].get("text", "")

    db.session.add(MessageLog(direction="in", whatsapp_no=wa_id, provider_msg_id=msg_id,
                              event_type=button_id and "button" or mtype, payload=msg))
    db.session.commit()

    handle_inbound(wa_id=wa_id, text=text, button_id=button_id)


def _process_status(status: dict):
    """sent / delivered / read / failed for messages we sent."""
    notif = Notification.query.filter_by(provider_msg_id=status.get("id")).first()
    if notif:
        notif.status = status.get("status")
    db.session.add(MessageLog(direction="in", whatsapp_no=status.get("recipient_id"),
                              provider_msg_id=status.get("id"), event_type="status", payload=status))
    db.session.commit()
    if status.get("status") == "failed":
        log.error("Delivery failed: %s", status.get("errors"))
