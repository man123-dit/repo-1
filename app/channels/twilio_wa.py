"""Twilio WhatsApp (Sandbox) adapter.

The Sandbox cannot show WhatsApp reply buttons, so buttons are sent as a numbered list
("Reply 1 for Yes, 2 for No"). The Twilio webhook maps the citizen's reply ("1" or "Yes")
back to the button id, so the bot logic does not change.
"""
import logging

import requests

from .base import Channel

log = logging.getLogger("twilio-channel")


def wa_address(number: str) -> str:
    """919109681568 -> whatsapp:+919109681568"""
    number = number.strip().removeprefix("whatsapp:").lstrip("+")
    return f"whatsapp:+{number}"


class TwilioChannel(Channel):
    def __init__(self, cfg):
        self.sid = cfg["TWILIO_ACCOUNT_SID"]
        self.auth = (self.sid, cfg["TWILIO_AUTH_TOKEN"])
        self.sender = wa_address(cfg["TWILIO_WHATSAPP_FROM"])
        self.url = f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/Messages.json"
        self.status_url = f"{cfg['PUBLIC_BASE_URL']}/webhook/twilio/status"

    def _post(self, to: str, body: str = "", media_url: str | None = None) -> dict:
        data = {"From": self.sender, "To": wa_address(to), "Body": body,
                "StatusCallback": self.status_url}
        if media_url:
            data["MediaUrl"] = media_url
        try:
            resp = requests.post(self.url, data=data, auth=self.auth, timeout=15)
            out = resp.json() if resp.content else {}
        except requests.RequestException as exc:
            log.error("Twilio request failed: %s", exc)
            return {"error": {"code": "network", "message": str(exc)}}
        if resp.status_code >= 400:
            # Common codes: 63015 = number has not joined the Sandbox, 20003 = wrong SID/token
            log.error("Twilio API error %s: %s", resp.status_code, out)
            return {"error": {"code": out.get("code"), "message": out.get("message")}}
        # Same shape as the Meta response, so the rest of the app works unchanged
        return {"messages": [{"id": out.get("sid")}], "twilio_status": out.get("status")}

    def send_text(self, to, text):
        return self._post(to, text)

    def send_buttons(self, to, body, buttons):
        options = "\n".join(f"*{i}* – {b['title']}" for i, b in enumerate(buttons, start=1))
        return self._post(to, f"{body}\n\nPlease reply with a number:\n{options}")

    def send_template(self, to, name, language="en", params=None):
        # Sandbox has no Meta templates; used only by the admin test button
        text = "Hello from the e-Seba proactive service delivery PoC." if name == "hello_world" else name
        if params:
            text += "\n" + " | ".join(str(p) for p in params)
        return self._post(to, text)

    def send_document(self, to, link, filename, caption=""):
        return self._post(to, caption or filename, media_url=link)
