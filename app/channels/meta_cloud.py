"""Meta WhatsApp Cloud API adapter (Graph API)."""
import logging

import requests

from .base import Channel

log = logging.getLogger("meta-channel")


class MetaCloudChannel(Channel):
    def __init__(self, cfg):
        self.url = (f"https://graph.facebook.com/{cfg['GRAPH_API_VERSION']}/"
                    f"{cfg['META_PHONE_NUMBER_ID']}/messages")
        self.headers = {"Authorization": f"Bearer {cfg['META_ACCESS_TOKEN']}",
                        "Content-Type": "application/json"}

    def _post(self, payload: dict) -> dict:
        payload = {"messaging_product": "whatsapp", **payload}
        resp = requests.post(self.url, json=payload, headers=self.headers, timeout=15)
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            # Common codes: 131030 = number not in test recipient list, 190 = bad/expired token
            log.error("Meta API error %s: %s", resp.status_code, data)
        return data

    def send_text(self, to, text):
        return self._post({"to": to, "type": "text", "text": {"body": text}})

    def send_buttons(self, to, body, buttons):
        return self._post({
            "to": to, "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": body},
                "action": {"buttons": [
                    {"type": "reply", "reply": {"id": b["id"], "title": b["title"][:20]}}
                    for b in buttons[:3]
                ]},
            },
        })

    def send_template(self, to, name, language="en", params=None):
        template = {"name": name, "language": {"code": language}}
        if params:
            template["components"] = [{
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in params],
            }]
        return self._post({"to": to, "type": "template", "template": template})

    def send_document(self, to, link, filename, caption=""):
        return self._post({"to": to, "type": "document",
                           "document": {"link": link, "filename": filename, "caption": caption}})
