"""Recreate the database with synthetic PoC data (deletes existing data).

Run:  python scripts/seed_dummy_data.py
Set DEMO_NUMBERS in .env first, e.g. DEMO_NUMBERS=919811111111,919822222222,...
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app.seed import seed  # noqa: E402

if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        seed()
