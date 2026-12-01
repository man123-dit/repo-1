"""What the citizen can apply for, as on the e-Seba portal's Apply New Services page.

Permanent Resident Certificate (PRC, earlier listed as Domicile) and Income Certificate have a full
form in the chat; every other
service opens the e-Seba portal.
"""
PORTAL_URL = "https://esebamanipur.mn.gov.in/"

CATEGORIES = [
    {"id": "CAT_REV", "title": "Revenue Department", "description": "PRC, Income, OBC, SC, ST certificates"},
    {"id": "CAT_EMP", "title": "Employment Exchange", "description": "Registration, renewal, transfer, vacancies"},
]

SERVICES = {
    "CAT_REV": [
        {"id": "PRC", "title": "Permanent Resident Certificate (PRC)", "form": True},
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
# Domicile and PRC are one certificate; only PRC is listed. DOM is kept so older Domicile applications still open.
ALL_SERVICES["DOM"] = {"id": "DOM", "title": "Domicile Certificate", "form": True}
SAME_SERVICE = {"DOM": ["DOM", "PRC"], "PRC": ["DOM", "PRC"]}

# Prefix of the application number on e-Seba (PRC 1/..., Domicile 2/..., Income 3/...)
APP_PREFIX = {"PRC": "1", "DOM": "2", "INC": "3"}

DOC_LABELS = {
    "photo": "Passport size Photograph",
    "voter_id": "Voter ID of applicant or parents",
    "id_proof": "Any identity proof of the applicant",
    "jamabandi_patta": "Upto date Jamabandi or Patta",
    "income_proof": "Income proof (salary slip, pension book or Lambu-verified certificate)",
}

# Mandatory documents per service; voter_id only from age 18
REQUIRED_DOCS = {
    "DOM": ["photo", "voter_id", "id_proof", "jamabandi_patta"],
    "PRC": ["photo", "voter_id", "id_proof", "jamabandi_patta"],
    "INC": ["photo", "id_proof", "jamabandi_patta"],
}
OPTIONAL_DOCS = {"DOM": [], "PRC": [], "INC": ["income_proof"]}

PURPOSES = {
    "DOM": ["Admission", "Employment", "Scholarship", "Other"],
    "PRC": ["Admission", "Employment", "Scholarship", "Other"],
    "INC": ["Scholarship", "Admission", "Welfare scheme", "Loan", "Other"],
}

MAX_PER_YEAR = 10            # Revenue Department: per service, per calendar year
