"""Simulator channel: nothing leaves the server. Every message is kept in the message log and
shown on the WhatsApp-style demo page (/simulator)."""
import uuid

from .base import Channel


class SimulatorChannel(Channel):
    def _ok(self):
        return {"messages": [{"id": f"sim.{uuid.uuid4().hex[:12]}"}]}

    def send_text(self, to, text):
        return self._ok()

    def send_buttons(self, to, body, buttons):
        return self._ok()

    def send_template(self, to, name, language="en", params=None):
        return self._ok()

    def send_document(self, to, link, filename, caption=""):
        return self._ok()
