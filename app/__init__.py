"""Flask app factory."""
import logging

from flask import Flask

from .config import Config
from .extensions import db


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    db.init_app(app)

    from . import models  # noqa: F401  (registers the tables)
    from . import eseba_models  # noqa: F401  (e-Seba source tables)
    from .assist import models as assist_models  # noqa: F401  (Citizen Services tables)
    from .mock_eseba import models as mock_eseba_models  # noqa: F401  (mock e-Seba API tables)
    from .api.health import bp as health_bp
    from .api.webhook import bp as webhook_bp
    from .api.webhook_twilio import bp as webhook_twilio_bp
    from .api.admin import bp as admin_bp
    from .api.eligibility import bp as eligibility_bp
    from .api.portal import bp as portal_bp
    from .api.dashboard import bp as dashboard_bp
    from .api.simulator import bp as simulator_bp
    from .api.data import bp as data_bp
    from .api.eseba_webhook import bp as eseba_webhook_bp
    from .assist.routes import bp as assist_bp
    from .mock_eseba.routes import bp as mock_eseba_bp

    app.register_blueprint(health_bp)
    app.register_blueprint(webhook_bp)
    app.register_blueprint(webhook_twilio_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(eligibility_bp)
    app.register_blueprint(portal_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(simulator_bp)
    app.register_blueprint(data_bp)
    app.register_blueprint(eseba_webhook_bp)
    app.register_blueprint(assist_bp)
    app.register_blueprint(mock_eseba_bp)

    @app.get("/")
    def index():
        from flask import redirect
        return redirect("/admin")

    with app.app_context():
        db.create_all()

    return app
