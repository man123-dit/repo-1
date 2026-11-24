"""Fake channel for local testing: prints messages to the terminal instead of sending them."""
import logging
import uuid

from .base import Channel

log = logging.getLogger("console-channel")


class ConsoleChannel(Channel):
    def _out(self, to, kind, content):
        msg_id = f"console.{uuid.uuid4().hex[:12]}"
        print(f"\n--- OUT to {to} [{kind}] ---\n{content}\n--- id {msg_id} ---\n", flush=True)
        return {"messages": [{"id": msg_id}]}

    def send_text(self, to, text):
        return self._out(to, "text", text)

    def send_buttons(self, to, body, buttons):
        btns = "  ".join(f"[{b['title']}] ({b['id']})" for b in buttons)
        return self._out(to, "buttons", f"{body}\n{btns}")

    def send_template(self, to, name, language="en", params=None):
        return self._out(to, "template", f"{name} ({language}) params={params or []}")

    def send_document(self, to, link, filename, caption=""):
        return self._out(to, "document", f"{filename} -> {link}\n{caption}")
