# Deploying the PoC on Render (no local network needed for WhatsApp)

The app runs on Render; Render talks to Meta. Your laptop only needs a browser (github.com, render.com).

## 1. Put the code on GitHub (browser only, no Git needed)

1. github.com → **New repository** → name `eseba-whatsapp-poc` → **Private** → Create.
2. On the empty repo page click **uploading an existing file**.
3. Drag **the contents** of the `proactive-wa-poc` folder (the folder with `run.py`) into the page:
   `app`, `scripts`, `run.py`, `requirements.txt`, `requirements-render.txt`, `README.md`,
   `DEPLOY_RENDER.md`, `.env.example`, `.gitignore`.
   **Never upload `.env`, `.venv`, `instance` or `poc.db`.**
4. **Commit changes**.

## 2. Create the database (Render Postgres, free)

1. render.com → sign up with GitHub → **New +** → **Postgres**.
2. Name `eseba-poc-db`, Region **Singapore**, Plan **Free** → Create.
3. When it is Available, copy the **Internal Database URL**.

## 3. Create the web service

1. **New +** → **Web Service** → connect GitHub → pick `eseba-whatsapp-poc`.
2. Settings:
   - Name: `eseba-poc` (the URL becomes `https://eseba-poc.onrender.com`, or similar)
   - Region: **Singapore** (same as the database)
   - Runtime: **Python 3**
   - Build Command: `pip install -r requirements.txt -r requirements-render.txt`
   - Start Command: `python scripts/init_db.py && gunicorn run:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 60`
   - Instance Type: **Free**
3. **Environment Variables** (Add Environment Variable for each):

| Key | Value |
| --- | --- |
| `PYTHON_VERSION` | `3.12.7` |
| `DATABASE_URL` | Internal Database URL from step 2 |
| `CHANNEL` | `console` first; change to `meta` once the token works |
| `API_KEY` | a long random password (used to log in to /admin) |
| `SECRET_KEY` | another long random string |
| `PUBLIC_BASE_URL` | `https://<your-service>.onrender.com` (fill after the first deploy if unknown) |
| `DEMO_NUMBERS` | e.g. `919109681568` (comma-separated, 91 + 10 digits) |
| `META_APP_SECRET` | App settings → Basic → App secret |
| `META_ACCESS_TOKEN` | token from Graph API Explorer / System user |
| `META_PHONE_NUMBER_ID` | `1457419280784970` |
| `META_WABA_ID` | `1691585805802747` |
| `META_VERIFY_TOKEN` | `eseba-poc-verify-2026` |
| `GRAPH_API_VERSION` | `v23.0` |

4. **Create Web Service**. Wait for "Live". Open `https://<service>.onrender.com/health` → `"status": "ok"`.

## 4. Use the admin page

`https://<service>.onrender.com/admin` → enter `API_KEY` → Run eligibility, Notify, Officer page,
Send test (`hello_world`), Reset demo data.

## 5. Connect Meta

1. Meta App Dashboard → WhatsApp → Configuration → Callback URL
   `https://<service>.onrender.com/webhook/whatsapp`, Verify token `eseba-poc-verify-2026` → Verify and save.
2. Webhook fields → **messages** → Subscribe.
3. On Render set `CHANNEL=meta` (Environment → Save; the service restarts).
4. From the demo phone send **Hi** to the test number → the menu arrives.
5. Admin page → Notify → the journey runs on WhatsApp.

## Notes

- Free services sleep after 15 minutes without traffic; the first request then takes about a minute.
  Open `/health` a few minutes before a demo.
- Data is in Render Postgres, so it survives restarts. Free Postgres databases expire after a period;
  re-create it if needed.
- To change code: edit the file on GitHub (pencil icon) → Commit → Render redeploys automatically.
