# Proactive Service Delivery – WhatsApp Bot PoC (Sprint 1–2)

Flask app with the database (20 tables), dummy citizen data, the WhatsApp webhook,
the Meta Cloud API adapter and a console adapter for testing without Meta.

## 1. Setup (Windows, VS Code terminal)

```powershell
cd proactive-wa-poc
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

In `.env`, for local testing without Meta, keep `CHANNEL=console` and set any value for
`META_APP_SECRET` (for example `local-test-secret`). Optionally set `DEMO_NUMBERS` to your
team's WhatsApp numbers (country code, no +), comma separated, five numbers.

## 2. Create the database and dummy data

```powershell
python scripts\seed_dummy_data.py
```

Prints the five demo citizens (one per scenario) and their numbers.

## 3. Run the app

```powershell
python run.py
```

Open http://localhost:5000/health – you should see `"status": "ok"` and the citizen count.

## 4. Test the bot without WhatsApp (second terminal, venv active)

```powershell
python scripts\simulate_inbound.py --from 919000000001 --text Hi
python scripts\simulate_inbound.py --from 919000000001 --button MENU_HELP --title Help
```

The bot's replies are printed in the first terminal (where `run.py` runs).
Recent messages: `GET http://localhost:5000/api/messages` with header `X-API-Key: dev-key`.

## 4b. Sprint 3: rule engine and Journey 1 (chat in the terminal)

After updating the code, re-run `pip install -r requirements.txt` (adds PyYAML) and
`python scripts\seed_dummy_data.py` (recreates the database with rules), then restart `python run.py`.

In a second terminal:

```powershell
python scripts\chat.py --from 919000000001
```

Then type:

```
:run            run the rule engine for all citizens
:notify         send this citizen's proactive notification
/J1_YES         tap the Yes button
/J1_AGREE       tap I Agree
<the 6-digit OTP shown by the bot>
STATUS
```

Demo citizens: 919000000001 PRC eligible · 919000000002 Income eligible (try /J1_INC_UPDATE) ·
919000000003 not registered · 919000000004 document missing · 919000000005 not eligible.
The registration and document links open pages that arrive in the next sprint.

Bot wording, buttons and settings: `app/bot_config/journeys.yaml`.
Eligibility rules: `app/rules/service_rules.json` (re-run the seed script after changing them).

## 4c. Sprint 4: certificates, mock e-Seba pages, officer approval

After updating the code: `pip install -r requirements.txt` (adds reportlab), add
`PUBLIC_BASE_URL=http://localhost:5000` to `.env`, re-run the seed script and restart the app.

| Scenario | What to do | What happens |
| --- | --- | --- |
| PRC (919000000001) | `:run`, `:notify`, `J1_YES`, `J1_AGREE`, OTP | Certificate PDF link arrives in the chat; open it in the browser and scan the QR code |
| Income (919000000002) | Same, then `J1_INC_CONFIRM` | Open http://localhost:5000/officer and click Approve; the certificate arrives in the chat |
| Not registered (919000000003) | `:notify`, open the link in the browser, complete registration | Eligibility notice arrives in the chat (Journey 1 starts) |
| Document missing (919000000004) | `:notify`, open the link, upload any file | Eligibility notice arrives in the chat (Journey 1 starts) |

Buttons can now be typed without the slash (e.g. `J1_YES`). Certificates are saved in `certificates/`
and are marked SPECIMEN (synthetic data, not valid certificates).

## 5. Switch to Meta (once the Meta app is ready)

1. Fill `META_APP_SECRET`, `META_ACCESS_TOKEN` (System User token), `META_PHONE_NUMBER_ID`,
   `META_WABA_ID` and `META_VERIFY_TOKEN` in `.env`; set `CHANNEL=meta` and set `PUBLIC_BASE_URL`
   to the public URL (Meta downloads the certificate PDF from it, and citizens open the portal links). Put real demo numbers in
   `DEMO_NUMBERS` and re-run the seed script.
2. Start `python run.py`, then expose port 5000 (ngrok `ngrok http 5000`, or VS Code Ports tab →
   forward 5000 → visibility Public).
3. Meta App Dashboard → WhatsApp → Configuration: Callback URL = `https://<public-url>/webhook/whatsapp`,
   Verify token = your `META_VERIFY_TOKEN` → Verify and save → subscribe to the `messages` field.
4. Send "Hi" from a verified demo phone to the test number: the menu with three buttons should arrive.
5. Business-initiated test:
   `POST /api/test/send` with header `X-API-Key: dev-key` and body
   `{"to": "91XXXXXXXXXX", "kind": "template", "name": "hello_world", "language": "en_US"}`.

## Project structure

```
run.py                     start the app
app/config.py              settings from .env
app/models.py              20 tables, grouped by layer
app/channels/              base.py (interface), meta_cloud.py, console.py
app/api/webhook.py         GET verification, POST messages and statuses, signature check
app/api/admin.py           /api/test/send, /api/messages
app/api/health.py          /health
app/bot/handler.py         Sprint 2 menu bot (replaced by the journey state machine in Sprint 5)
scripts/seed_dummy_data.py dummy citizens and the five demo scenarios
scripts/simulate_inbound.py fake Meta webhook for local testing
```

Next sprints: ingestion layer, rule engine with the four outcomes, YAML bot configuration and
journey state machine, certificate PDF, mock e-Seba portal pages.
