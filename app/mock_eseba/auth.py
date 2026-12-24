"""Lightweight in-memory OTP store and HS256 JWT helpers (stdlib only, no extra packages)."""
import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import current_app, g, jsonify, request

from ..extensions import db
from .models import MockCitizen

# phoneNumber -> (otp, expires_at_utc)
OTP_STORE: dict[str, tuple[str, datetime]] = {}
OTP_TTL_MINUTES = 10
JWT_TTL_SECONDS = 24 * 3600


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _jwt_secret() -> bytes:
    return current_app.config["SECRET_KEY"].encode("utf-8")


def create_jwt(citizen: MockCitizen) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(citizen.citizen_id),
        "citizenId": citizen.citizen_id,
        "mobileNumber": citizen.mobile_number,
        "role": citizen.type or "Citizen",
        "iat": now,
        "exp": now + JWT_TTL_SECONDS,
    }
    head = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_jwt_secret(), f"{head}.{body}".encode("ascii"), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64url_encode(sig)}"


def decode_jwt(token: str) -> dict | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    head, body, sig = parts
    expected = _b64url_encode(
        hmac.new(_jwt_secret(), f"{head}.{body}".encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if payload.get("exp", 0) < int(time.time()):
        return None
    return payload


def generate_otp(phone: str) -> str:
    code = f"{100000 + secrets.randbelow(900000)}"
    OTP_STORE[phone] = (code, datetime.utcnow() + timedelta(minutes=OTP_TTL_MINUTES))
    return code


def verify_and_pop_otp(phone: str, otp: str) -> str:
    """Returns: 'ok' | 'missing' | 'expired' | 'invalid'."""
    record = OTP_STORE.get(phone)
    if not record:
        return "missing"
    stored_otp, expires_at = record
    if datetime.utcnow() > expires_at:
        OTP_STORE.pop(phone, None)
        return "expired"
    if stored_otp != otp:
        return "invalid"
    OTP_STORE.pop(phone, None)
    return "ok"


def require_jwt(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return jsonify({"success": False, "message": "Unauthorized"}), 401
        token = auth[7:].strip()
        payload = decode_jwt(token)
        if not payload:
            return jsonify({"success": False, "message": "Unauthorized"}), 401
        citizen = db.session.get(MockCitizen, payload.get("citizenId"))
        if not citizen or not citizen.is_active:
            return jsonify({"success": False, "message": "User not identified."}), 401
        g.mock_citizen = citizen
        return fn(*args, **kwargs)

    return wrapper
