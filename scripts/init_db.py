"""Run at server start (Render): create tables, and seed demo data only if the database is empty.

Run:  python scripts/init_db.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app.models import Citizen  # noqa: E402
from app.seed import seed  # noqa: E402

if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        if Citizen.query.count() == 0:
            print("Empty database: seeding demo data")
            seed()
        else:
            print(f"Database already has {Citizen.query.count()} citizens: keeping data")
