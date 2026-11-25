"""Twilio WhatsApp adapter (Sandbox or trial sender).

Buttons are sent as a numbered list ("Reply 1 for Yes, 2 for No"); the Twilio webhook maps the
reply back to the button id, so the bot logic does not change.

Some Twilio senders (for example the WhatsApp trial number) reject free-form text with error
21654 "ContentSid Required". In that case the adapter sends the same message through a generic
Content template whose whole body is one variable ({{1}}). The templates are created once
through the Twilio Content API and reused.
"""
import json
import logging

import requests

from .base import Channel

log = logging.getLogger("twilio-channel")
CONTENT_API = "https://content.twilio.com/v1/Content"
_content_cache: dict[str, str] = {}     # friendly_name -> ContentSid, per process
_template_only = {"on": False}          # set after the first 21654, to skip the free-form attempt


def wa_address(number: str) -> str:
    """919109681568 -> whatsapp:+919109681568"""
    number = number.strip().removeprefix("whatsapp:").lstrip("+")
    return f"whatsapp:+{number}"


class TwilioChannel(Channel):
    def __init__(self, cfg):
        self.sid = cfg["TWILIO_ACCOUNT_SID"]
        self.auth = (self.sid, cfg["TWILIO_AUTH_TOKEN"])
        self.sender = wa_address(cfg["TWILIO_WHATSAPP_FROM"])
        self.base = cfg["PUBLIC_BASE_URL"]
        self.url = f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/Messages.json"
        self.status_url = f"{self.base}/webhook/twilio/status"

    # ---------- Content templates ----------
    def _content_sid(self, name: str, definition: dict) -> str | None:
        if name in _content_cache:
            return _content_cache[name]
        try:
            resp = requests.get(CONTENT_API, params={"PageSize": 100}, auth=self.auth, timeout=15)
            for item in (resp.json() if resp.content else {}).get("contents", []):
                if item.get("friendly_name") == name:
                    _content_cache[name] = item["sid"]
                    return item["sid"]
            resp = requests.post(CONTENT_API, json={"friendly_name": name, "language": "en", **definition},
                                 auth=self.auth, timeout=15)
            data = resp.json() if resp.content else {}
            if resp.status_code >= 400:
                log.error("Twilio Content API error %s: %s", resp.status_code, data)
                return None
            _content_cache[name] = data["sid"]
            log.info("Created Twilio content template %s = %s", name, data["sid"])
            return data["sid"]
        except requests.RequestException as exc:
            log.error("Twilio Content API request failed: %s", exc)
            return None

    def _text_sid(self):
        return self._content_sid("eseba_poc_text", {
            "variables": {"1": "Hello"},
            "types": {"twilio/text": {"body": "{{1}}"}},
        })

    def _media_sid(self):
        return self._content_sid("eseba_poc_media", {
            "variables": {"1": "Your certificate", "2": "sample.pdf"},
            "types": {"twilio/media": {"body": "{{1}}", "media": [f"{self.base}/files/{{{{2}}}}"]}},
        })

    # ---------- sending ----------
    def _send(self, data: dict) -> tuple[int, dict]:
        data = {"From": self.sender, "StatusCallback": self.status_url, **data}
        try:
            resp = requests.post(self.url, data=data, auth=self.auth, timeout=15)
            return resp.status_code, (resp.json() if resp.content else {})
        except requests.RequestException as exc:
            log.error("Twilio request failed: %s", exc)
            return 599, {"code": "network", "message": str(exc)}

    def _post(self, to: str, body: str = "", media_url: str | None = None) -> dict:
        to_addr = wa_address(to)
        if _template_only["on"]:
            status, out = 400, {"code": 21654}
        else:
            data = {"To": to_addr, "Body": body}
            if media_url:
                data["MediaUrl"] = media_url
            status, out = self._send(data)

        if status >= 400 and out.get("code") == 21654:
            _template_only["on"] = True
            # Sender accepts templates only: resend through the generic Content template
            prefix = f"{self.base}/files/"
            if media_url and media_url.startswith(prefix):
                sid, variables = self._media_sid(), {"1": body or "Your document", "2": media_url[len(prefix):]}
            else:
                text = body + (f"\n{media_url}" if media_url else "")
                sid, variables = self._text_sid(), {"1": text}
            if sid:
                status, out = self._send({"To": to_addr, "ContentSid": sid,
                                          "ContentVariables": json.dumps(variables)})

        if status >= 400:
            # Common codes: 63015 = number has not joined the Sandbox, 20003 = wrong SID/token,
            # 63016 = outside the 24-hour window (the citizen must message first)
            log.error("Twilio API error %s: %s", status, out)
            return {"error": {"code": out.get("code"), "message": out.get("message")}}
        # Same shape as the Meta response, so the rest of the app works unchanged
        return {"messages": [{"id": out.get("sid")}], "twilio_status": out.get("status")}

    def send_text(self, to, text):
        return self._post(to, text)

    def send_buttons(self, to, body, buttons):
        options = "\n".join(f"*{i}* – {b['title']}" for i, b in enumerate(buttons, start=1))
        return self._post(to, f"{body}\n\nPlease reply with a number:\n{options}")

    def send_template(self, to, name, language="en", params=None):
        # Used only by the admin test button
        text = "Hello from the e-Seba proactive service delivery PoC." if name == "hello_world" else name
        if params:
            text += "\n" + " | ".join(str(p) for p in params)
        return self._post(to, text)

    def send_document(self, to, link, filename, caption=""):
        return self._post(to, caption or filename, media_url=link)
