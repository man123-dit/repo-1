"""Chat with the bot from the terminal as if you were a citizen on WhatsApp (app must be running).

  python scripts/chat.py --from 919000000001

Type a message and press Enter. To tap a button, type its id (e.g. J1_YES or /J1_YES)
Commands:  :run      run the rule engine for everyone (scheduled run)
           :notify   send this citizen's proactive notification from the latest run
           :quit     exit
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
p = argparse.ArgumentParser()
p.add_argument("--from", dest="wa", required=True)
p.add_argument("--base", default="http://localhost:5000")
args = p.parse_args()

SECRET = os.getenv("META_APP_SECRET", "")
API = {"X-API-Key": os.getenv("API_KEY", "dev-key")}
last_id = 0
shown_buttons: set = set()


def post_inbound(text=None, button=None):
    msg = ({"type": "interactive", "interactive": {"type": "button_reply",
                                                  "button_reply": {"id": button, "title": button}}}
           if button else {"type": "text", "text": {"body": text}})
    payload = {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "messages": [{"from": args.wa, "id": f"wamid.SIM{uuid.uuid4().hex}",
                      "timestamp": str(int(time.time())), **msg}]}}]}]}
    raw = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if SECRET:
        headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    r = requests.post(f"{args.base}/webhook/whatsapp", data=raw, headers=headers, timeout=15)
    if r.status_code != 200:
        print(f"  ! webhook returned {r.status_code} {r.text}")


def show_replies():
    global last_id, shown_buttons
    time.sleep(0.3)
    rows = requests.get(f"{args.base}/api/messages", params={"wa": args.wa, "after_id": last_id},
                        headers=API, timeout=10).json()
    for m in rows:
        last_id = max(last_id, m["id"])
        if m["dir"] != "out":
            continue
        print(f"\nBOT> {m['text']}")
        if m.get("link"):
            print(f"     [document] {m['link']}")
        if m.get("buttons"):
            shown_buttons = {b["id"] for b in m["buttons"]}
        for b in m.get("buttons") or []:
            print(f"     [{b['title']}]  -> type {b['id']}")
    print()


# start after existing history
hist = requests.get(f"{args.base}/api/messages", params={"wa": args.wa}, headers=API, timeout=10).json()
last_id = max([m["id"] for m in hist], default=0)
print(f"Chatting as {args.wa}. Type :quit to exit.\n")

while True:
    try:
        line = input("YOU> ").strip()
    except (EOFError, KeyboardInterrupt):
        break
    if not line:
        continue
    if line == ":quit":
        break
    if line == ":run":
        print(requests.post(f"{args.base}/api/eligibility/run", json={}, headers=API, timeout=30).json())
        continue
    if line == ":notify":
        res = requests.get(f"{args.base}/api/eligibility/results", headers=API, timeout=10).json()
        ids = sorted({r["citizen_id"] for r in res if r["whatsapp"] == args.wa})
        if not ids:
            print("  ! No result for this number. Run :run first.")
            continue
        print(requests.post(f"{args.base}/api/notify/whatsapp", json={"citizen_ids": ids},
                            headers=API, timeout=30).json())
    elif line.startswith("/"):
        post_inbound(button=line[1:])
    elif line.upper() in shown_buttons:
        post_inbound(button=line.upper())
    else:
        post_inbound(text=line)
    show_replies()
