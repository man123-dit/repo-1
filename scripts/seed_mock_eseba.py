"""Seed the mock e-Seba Manipur API tables without touching the existing PoC tables.

Run:  python scripts/seed_mock_eseba.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app.mock_eseba.seed import seed_mock_eseba  # noqa: E402

if __name__ == "__main__":
    reset = "--reset" in sys.argv
    app = create_app()
    with app.app_context():
        counts = seed_mock_eseba(reset=reset)
        print("Mock e-Seba API tables seeded:", counts)
        print("Sample citizens: 9876543210 (active), 9876543211 (active), 9876543212 (inactive)")
        print("Sample application numbers: 16/202611210001 (Approved + PDF), 16/202611210002 (Submitted)")
        print("Department ID: 5 (Revenue Department) | Service IDs: 1=PRC, 2=Domicile, 3=Income, 4=Caste")
