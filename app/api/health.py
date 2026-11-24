"""Health check: open http://localhost:5000/health to confirm the app is running."""
from flask import Blueprint, current_app, jsonify

from ..extensions import db
from ..models import Citizen

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    return jsonify(status="ok",
                   channel=current_app.config["CHANNEL"],
                   citizens=db.session.query(Citizen).count())
