"""Send a fake Meta webhook to your local app, so you can test the bot without WhatsApp.

Examples (app must be running: python run.py):
  python scripts/simulate_inbound.py --from 919000000001 --text Hi
  python scripts/simulate_inbound.py --from 919000000001 --button MENU_HELP --title Help
"""
import argparse
import hashlib
import hmac
import json
import os
import time
import uuid

import requests
from dotenv import load_dotenv

load_dotenv()

parser = argparse.ArgumentParser()
parser.add_argument("--from", dest="wa_id", required=True, help="Sender number, e.g. 919000000001")
parser.add_argument("--text", help="Text message body")
parser.add_argument("--button", help="Button reply id, e.g. MENU_HELP")
parser.add_argument("--title", default="", help="Button title")
parser.add_argument("--url", default="http://localhost:5000/webhook/whatsapp")
args = parser.parse_args()

if args.button:
    message = {"type": "interactive",
               "interactive": {"type": "button_reply", "button_reply": {"id": args.button, "title": args.title}}}
else:
    message = {"type": "text", "text": {"body": args.text or "Hi"}}

payload = {
    "object": "whatsapp_business_account",
    "entry": [{"id": "WABA_ID", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15550000000", "phone_number_id": "PHONE_ID"},
        "contacts": [{"wa_id": args.wa_id, "profile": {"name": "Test User"}}],
        "messages": [{"from": args.wa_id, "id": f"wamid.SIM{uuid.uuid4().hex}",
                      "timestamp": str(int(time.time())), **message}],
    }}]}],
}

raw = json.dumps(payload).encode()
secret = os.getenv("META_APP_SECRET", "")
headers = {"Content-Type": "application/json"}
if secret:
    headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()

resp = requests.post(args.url, data=raw, headers=headers, timeout=10)
print(resp.status_code, resp.text)
