"""Send through the active channel and write the audit log."""
from ..channels import get_channel
from ..extensions import db
from ..models import MessageLog


def send(wa_id: str, kind: str, **kwargs) -> dict:
    channel = get_channel()
    result = getattr(channel, f"send_{kind}")(wa_id, **kwargs)
    msg_id = (result.get("messages") or [{}])[0].get("id")
    db.session.add(MessageLog(direction="out", whatsapp_no=wa_id, provider_msg_id=msg_id,
                              event_type=kind, payload={"request": kwargs, "response": result}))
    db.session.commit()
    return result


def provider_id(result: dict) -> str | None:
    return (result.get("messages") or [{}])[0].get("id")
