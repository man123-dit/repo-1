"""One-time passwords: 6 digits, stored as a salted hash, limited lifetime and attempts."""
import hashlib
import secrets
from datetime import datetime, timedelta

from flask import current_app

from .. import bot_config
from ..extensions import db
from ..models import Otp


def _hash(citizen_id: str, code: str) -> str:
    salt = current_app.config["API_KEY"] + citizen_id
    return hashlib.sha256((salt + code).encode()).hexdigest()


def create(citizen_id: str) -> str:
    """Invalidate old OTPs for the citizen and return a new code."""
    Otp.query.filter_by(citizen_id=citizen_id).delete()
    code = f"{secrets.randbelow(1_000_000):06d}"
    ttl = bot_config.setting("otp_ttl_minutes")
    db.session.add(Otp(citizen_id=citizen_id, otp_hash=_hash(citizen_id, code),
                       expires_at=datetime.utcnow() + timedelta(minutes=ttl), attempts=0))
    db.session.commit()
    return code


def verify(citizen_id: str, code: str) -> tuple[str, int]:
    """Returns (result, attempts_left). result: ok | invalid | expired | locked | none"""
    otp = Otp.query.filter_by(citizen_id=citizen_id).first()
    max_attempts = bot_config.setting("otp_max_attempts")
    if otp is None:
        return "none", 0
    if datetime.utcnow() > otp.expires_at:
        return "expired", 0
    if otp.otp_hash == _hash(citizen_id, code.strip()):
        db.session.delete(otp)
        db.session.commit()
        return "ok", 0
    otp.attempts += 1
    db.session.commit()
    left = max_attempts - otp.attempts
    if left <= 0:
        db.session.delete(otp)
        db.session.commit()
        return "locked", 0
    return "invalid", left
