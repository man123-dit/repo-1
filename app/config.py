"""Settings read from the .env file."""
import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    CHANNEL = os.getenv("CHANNEL", "console").lower()

    _db_url = os.getenv("DATABASE_URL", "sqlite:///poc.db")
    if _db_url.startswith(("postgres://", "postgresql://")):
        # Render gives postgresql://...; SQLAlchemy needs the driver name (psycopg 3)
        _db_url = "postgresql+psycopg://" + _db_url.split("://", 1)[1]
    SQLALCHEMY_DATABASE_URI = _db_url
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    META_APP_SECRET = os.getenv("META_APP_SECRET", "")
    META_ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN", "")
    META_PHONE_NUMBER_ID = os.getenv("META_PHONE_NUMBER_ID", "")
    META_WABA_ID = os.getenv("META_WABA_ID", "")
    META_VERIFY_TOKEN = os.getenv("META_VERIFY_TOKEN", "")
    GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v23.0")

    # Twilio WhatsApp Sandbox (CHANNEL=twilio)
    TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    TWILIO_WHATSAPP_FROM = os.getenv("TWILIO_WHATSAPP_FROM", "+17372212163").strip()   # Sandbox number

    VERIFY_SIGNATURE = os.getenv("VERIFY_SIGNATURE", "true").lower() == "true"
    TWILIO_VERIFY_SIGNATURE = os.getenv("TWILIO_VERIFY_SIGNATURE",
                                        os.getenv("VERIFY_SIGNATURE", "true")).lower() == "true"
    API_KEY = os.getenv("API_KEY", "dev-key")
    SECRET_KEY = os.getenv("SECRET_KEY", "change-me-" + os.getenv("API_KEY", "dev-key"))   # admin login session

    # Public address of this app: http://localhost:5000 locally, the ngrok / VS Code URL with Meta
    PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:5000").rstrip("/")
    CERT_DIR = os.getenv("CERT_DIR", "certificates")

    # Real (or mock) e-Seba Manipur Department API integration
    ESEBA_API_ENABLED = os.getenv("ESEBA_API_ENABLED", "false").lower() == "true"
    ESEBA_BASE_URL = os.getenv("ESEBA_BASE_URL", "https://esebadepartment.mn.gov.in").rstrip("/")
    ESEBA_API_TIMEOUT = int(os.getenv("ESEBA_API_TIMEOUT", "15"))
    ESEBA_DEFAULT_OFFICE_ID = int(os.getenv("ESEBA_DEFAULT_OFFICE_ID", "30"))
    ESEBA_DEFAULT_CIRCLE_ID = int(os.getenv("ESEBA_DEFAULT_CIRCLE_ID", "31"))

    # e-Seba Officer / Department Portal (ASP.NET MVC cookie-session web app)
    ESEBA_OFFICER_BASE_URL = os.getenv("ESEBA_OFFICER_BASE_URL", "").rstrip("/")
    ESEBA_OFFICER_TIMEOUT = int(os.getenv("ESEBA_OFFICER_TIMEOUT", "20"))

    # Shared secret for inbound status notifications from e-Seba (POST /api/webhooks/eseba-status)
    ESEBA_WEBHOOK_SECRET = os.getenv("ESEBA_WEBHOOK_SECRET", "").strip()

    # Stage 2 real-time dual-write into DIT's eseba_dit.whatsapp_service schema
    WS_DATABASE_URL = os.getenv("WS_DATABASE_URL", "").strip()
    WS_SYNC_ENABLED = os.getenv("WS_SYNC_ENABLED", "true").lower() == "true"

    # Optional staging citizen credentials for automated JWT login (Option A testing)
    # Single account: ESEBA_TEST_USERNAME + ESEBA_TEST_PASSWORD
    # Multiple accounts: ESEBA_TEST_USERS=user1:pass1,user2:pass2 (never commit real passwords)
    ESEBA_TEST_USERNAME = os.getenv("ESEBA_TEST_USERNAME", "").strip()
    ESEBA_TEST_PASSWORD = os.getenv("ESEBA_TEST_PASSWORD", "").strip()
    ESEBA_TEST_USERS = os.getenv("ESEBA_TEST_USERS", "").strip()

    @classmethod
    def eseba_test_accounts(cls) -> list[tuple[str, str]]:
        accounts: list[tuple[str, str]] = []
        raw = cls.ESEBA_TEST_USERS or os.getenv("ESEBA_TEST_USERS", "").strip()
        if raw:
            for item in raw.split(","):
                item = item.strip()
                if ":" in item:
                    u, p = item.split(":", 1)
                    if u.strip() and p.strip():
                        accounts.append((u.strip(), p.strip()))
        if not accounts:
            u = cls.ESEBA_TEST_USERNAME or os.getenv("ESEBA_TEST_USERNAME", "").strip()
            p = cls.ESEBA_TEST_PASSWORD or os.getenv("ESEBA_TEST_PASSWORD", "").strip()
            if u and p:
                accounts.append((u, p))
        return accounts
