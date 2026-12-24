"""What the citizen can apply for, as on the e-Seba portal's Apply New Services page.

Permanent Resident Certificate (PRC, serviceId=1), Domicile Certificate (DOM, serviceId=2), and
Income Certificate (INC, serviceId=3) are separate services with full forms in the chat; every other
service opens the e-Seba portal.
"""
PORTAL_URL = "https://esebamanipur.mn.gov.in/"

CATEGORIES = [
    {"id": "CAT_REV", "title": "Revenue Department", "description": "PRC, Domicile, Income, OBC, SC, ST certificates"},
    {"id": "CAT_EMP", "title": "Employment Exchange", "description": "Registration, renewal, transfer, vacancies"},
]

SERVICES = {
    "CAT_REV": [
        {"id": "PRC", "title": "Permanent Resident Certificate (PRC)", "form": True},
        {"id": "DOM", "title": "Domicile Certificate", "form": True},
        {"id": "INC", "title": "Income Certificate", "form": True},
        {"id": "OBC", "title": "OBC Certificate", "form": False},
        {"id": "SC", "title": "SC Certificate", "form": False},
        {"id": "ST", "title": "ST Certificate", "form": False},
    ],
    "CAT_EMP": [
        {"id": "EE_REG", "title": "Registration in Employment Exchange", "form": False},
        {"id": "EE_VAC", "title": "Application against Vacancy", "form": False},
        {"id": "EE_REN", "title": "Renewal of Registration", "form": False},
        {"id": "EE_TRF", "title": "Transfer of Registration", "form": False},
        {"id": "EE_UPD", "title": "Updating Qualification, Experience", "form": False},
    ],
}

ALL_SERVICES = {s["id"]: s for group in SERVICES.values() for s in group}
# PRC (serviceId=1) and Domicile (serviceId=2) are separate services on e-Seba.
SAME_SERVICE = {}

# Prefix of the application number on e-Seba (PRC 1/..., Domicile 2/..., Income 3/...)
APP_PREFIX = {"PRC": "1", "DOM": "2", "INC": "3"}

DOC_LABELS = {
    "passPort": "Passport size Photograph",
    "voterId": "Voter ID of applicant or parents",
    "idProof": "Any identity proof of the applicant",
    "landDoc": "Upto date Jamabandi or Patta",
    "salarySlipOfParent": "Salary slip of parent",
    "bankSlipOfParent": "Photocopy of pension book with latest bank slip of parent",
    "unemploymentOrOccupation": "Unemployment or Occupation Certificate specifying income duly verified by concerned Lambu",
    "otherDoc1": "Other Document if Any",
    "otherDoc2": "Other Document if Any",
    "otherDoc3": "Other Document if Any",
}

# Exact document keys from e-Seba /api/ui/schema/{2,3}
REQUIRED_DOCS = {
    "DOM": ["passPort", "voterId", "idProof", "landDoc"],
    "PRC": ["passPort", "voterId", "idProof", "landDoc"],
    "INC": ["passPort", "voterId", "idProof"],
}
OPTIONAL_DOCS = {
    "DOM": ["otherDoc1", "otherDoc2", "otherDoc3"],
    "PRC": ["otherDoc1", "otherDoc2", "otherDoc3"],
    "INC": ["salarySlipOfParent", "bankSlipOfParent", "unemploymentOrOccupation", "otherDoc1"],
}

PURPOSES = {
    "DOM": ["Admission", "Employment", "Scholarship", "Other"],
    "PRC": ["Admission", "Employment", "Scholarship", "Other"],
    "INC": ["Scholarship", "Admission", "Welfare scheme", "Loan", "Other"],
}

MAX_PER_YEAR = 10            # Revenue Department: per service, per calendar year
