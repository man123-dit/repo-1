"""Internal endpoints (need header X-API-Key). Used to push test messages and inspect logs."""
from functools import wraps

from flask import Blueprint, abort, current_app, jsonify, request

from ..bot.messaging import send
from ..models import MessageLog

bp = Blueprint("admin", __name__, url_prefix="/api")


def require_key(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if request.headers.get("X-API-Key") != current_app.config["API_KEY"]:
            abort(401)
        return fn(*args, **kwargs)
    return wrapper


@bp.post("/test/send")
@require_key
def test_send():
    """Body: {"to": "91XXXXXXXXXX", "kind": "template", "name": "hello_world", "language": "en_US"}
          or {"to": "...", "kind": "text", "text": "Hello"}"""
    data = request.get_json(force=True)
    to, kind = data.pop("to"), data.pop("kind", "text")
    return jsonify(send(to, kind, **data))


@bp.get("/messages")
@require_key
def messages():
    """Recent messages. Query: ?wa=919000000001&after_id=10 (used by scripts/chat.py)."""
    q = MessageLog.query
    if request.args.get("wa"):
        q = q.filter_by(whatsapp_no=request.args["wa"])
    if request.args.get("after_id"):
        q = q.filter(MessageLog.id > int(request.args["after_id"]))
    rows = q.order_by(MessageLog.id.desc()).limit(50).all()
    out = []
    for r in reversed(rows):
        req = (r.payload or {}).get("request", {}) if r.direction == "out" else {}
        out.append({"id": r.id, "dir": r.direction, "wa": r.whatsapp_no, "type": r.event_type,
                    "text": req.get("text") or req.get("body") or req.get("caption"),
                    "buttons": req.get("buttons"), "link": req.get("link"), "at": r.created_at.isoformat()})
    return jsonify(out)
