"""Synthetic e-Seba data for the PoC: about 1,000 residents in Manipur households, written into the
e-Seba schema tables (es_*), plus the five demo citizens (DEMO1 to DEMO5).

All names, numbers and addresses are generated. The geography (districts and sub-divisions)
follows Manipur's administrative units so that the data and certificates look familiar.
"""
import random
from datetime import date, datetime, timedelta

from .eseba_models import (EsApplicationSubmission, EsAttachment, EsCertificateIssued, EsCitizen, EsDistrict,
                           EsHousehold, EsIncomeDetail, EsOffice, EsPrcDetail, EsService, EsSubdivision,
                           GrResidence)
from .extensions import db

TARGET_RESIDENTS = 1000

# district: (code, {sub-division: [(locality, post office, police station, pincode), ...]})
GEOGRAPHY = {
    "Imphal West": ("IW", {
        "Lamphel": [("Lamphelpat", "Lamphelpat", "Lamphel", "795004"), ("Langol", "Lamphelpat", "Lamphel", "795004"),
                    ("Sagolband", "Imphal", "Imphal", "795001"), ("Keishampat", "Imphal", "Imphal", "795001")],
        "Lamsang": [("Lamsang Bazar", "Lamsang", "Lamsang", "795113"), ("Phayeng", "Lamsang", "Lamsang", "795113")],
        "Patsoi": [("Patsoi Part II", "Patsoi", "Patsoi", "795146"), ("Konthoujam", "Patsoi", "Patsoi", "795146")],
        "Wangoi": [("Wangoi Bazar", "Wangoi", "Wangoi", "795009"), ("Mayang Imphal", "Mayang Imphal", "Mayang Imphal", "795132")],
    }),
    "Imphal East": ("IE", {
        "Porompat": [("Porompat", "Porompat", "Porompat", "795005"), ("Khurai", "Khurai", "Lamlai", "795010")],
        "Keirao Bitra": [("Keirao", "Keirao", "Irilbung", "795010"), ("Bitra", "Keirao", "Irilbung", "795010")],
        "Sawombung": [("Sawombung", "Sawombung", "Sagolmang", "795010"), ("Sagolmang", "Sawombung", "Sagolmang", "795010")],
    }),
    "Thoubal": ("TB", {
        "Thoubal": [("Thoubal Athokpam", "Thoubal", "Thoubal", "795138"), ("Khangabok", "Khangabok", "Thoubal", "795138")],
        "Lilong": [("Lilong Haoreibi", "Lilong", "Lilong", "795130"), ("Lilong Chajing", "Lilong", "Lilong", "795130")],
    }),
    "Bishnupur": ("BP", {
        "Bishnupur": [("Bishnupur Ward 4", "Bishnupur", "Bishnupur", "795126")],
        "Moirang": [("Moirang Bazar", "Moirang", "Moirang", "795133"), ("Thamnapokpi", "Moirang", "Moirang", "795133")],
        "Nambol": [("Nambol Awang", "Nambol", "Nambol", "795134")],
    }),
    "Kakching": ("KC", {
        "Kakching": [("Kakching Wairi", "Kakching", "Kakching", "795103"), ("Kakching Khunou", "Kakching", "Kakching", "795103")],
        "Waikhong": [("Waikhong", "Waikhong", "Waikhong", "795103")],
    }),
}

SURNAMES = ["Laishram", "Ningthoujam", "Khumanthem", "Thokchom", "Sorokhaibam", "Haobam", "Wahengbam",
            "Yumnam", "Oinam", "Konsam", "Moirangthem", "Akoijam", "Chingakham", "Kshetrimayum",
            "Ningombam", "Sapam", "Elangbam", "Thangjam", "Leishangthem", "Huidrom"]
MALE = ["Tomba", "Ibomcha", "Bijoy", "Rakesh", "Sanjoy", "Premjit", "Ibungo", "Rajen", "Naoba", "Suresh",
        "Bikram", "Inaocha", "Dhanabir", "Romen", "Somorjit", "Kiran", "Herojit", "Tiken", "Amarjit", "Nongdren"]
FEMALE = ["Sanatombi", "Bembem", "Thoibi", "Ranjita", "Memcha", "Linthoi", "Roshni", "Babysana", "Ningol",
          "Sushila", "Ibemhal", "Chaoba", "Bina", "Rina", "Sangita", "Pinky", "Sunita", "Thoithoi"]
OCCUPATIONS = [("Farmer", (60000, 180000)), ("Teacher", (240000, 480000)), ("Shopkeeper", (120000, 300000)),
               ("Driver", (90000, 180000)), ("Weaver", (60000, 120000)), ("Business", (200000, 600000)),
               ("Government employee", (300000, 800000)), ("Labourer", (50000, 110000))]
DOC_NAMES = {"photo": "Passport-size photograph", "voter_id": "Voter ID (EPIC)", "id_proof": "Proof of identity",
             "jamabandi_patta": "Up-to-date Jamabandi / Patta", "income_proof": "Income proof"}
SERVICES = [(1, 101, "Permanent Resident Certificate"), (2, 102, "Income Certificate"),
            (3, 103, "Domicile Certificate")]


def _name(gender):
    return random.choice(MALE if gender == "M" else FEMALE)


def _dob(age):
    return date.today() - timedelta(days=int(age * 365.25) + random.randint(0, 360))


def _age_child():
    # Extra weight on 16 to 18, the age group the PRC journey targets
    return random.choice([16, 17, 18] * 4 + list(range(3, 30)))


class _Ids:
    def __init__(self):
        self.n = {}

    def next(self, key, start):
        self.n[key] = self.n.get(key, start) + 1
        return self.n[key]


def build_masters():
    district_rows, sub_rows, office_rows = [], [], []
    sid = oid = 0
    for d_i, (dname, (dcode, subs)) in enumerate(GEOGRAPHY.items(), start=1):
        district_rows.append(EsDistrict(district_id=d_i, district_name=dname, district_code=dcode))
        for sname in subs:
            sid += 1
            oid += 1
            sub_rows.append(EsSubdivision(subdivision_id=sid, district_id=d_i, subdivision_name=sname))
            office_rows.append(EsOffice(office_id=oid, office_name=f"SDO {sname}", district_id=d_i,
                                        subdivision_id=sid, office_type="SDO",
                                        contact_person="Designated Officer (Demo)", code=f"SDO-{dcode}-{sid:02d}"))
    db.session.add_all(district_rows)
    db.session.flush()
    db.session.add_all(sub_rows)
    db.session.flush()
    db.session.add_all(office_rows)
    db.session.add_all([EsService(service_id=i, service_code=code, department_id=1, service_name=n)
                        for i, code, n in SERVICES])
    db.session.flush()
    return {s.subdivision_id: s for s in sub_rows}


def _person(ids, hh, sub, loc, rel, gender, age, surname, father, mother, registered, since, rows, demo=None):
    po, ps, pin = loc[1], loc[2], loc[3]
    cid = ids.next("citizen", 100000)
    first = demo["first"] if demo else _name(gender)
    full = demo["name"] if demo else f"{surname} {first} {'Singh' if gender == 'M' else random.choice(['Devi', 'Chanu'])}"
    dob = _dob(age)
    mobile = f"7{random.randint(100000000, 999999999)}"           # synthetic, never messaged
    c = EsCitizen(citizen_id=cid, manipur_citizen_id=demo["id"] if demo else f"MN{hh.district_code}{cid:07d}",
                  mobile_number=mobile, full_name=full, first_name=first, last_name=surname,
                  father_name=father, mother_name=mother, gender="Male" if gender == "M" else "Female",
                  marital_status="Married" if rel in ("head", "spouse") else "Unmarried", date_of_birth=dob,
                  area=random.choice(["Urban", "Rural"]), house_no=hh.house_no, permanent_address_line=loc[0],
                  permanent_city_town=loc[0], permanent_district_id=sub.district_id,
                  permanent_subdivision_id=sub.subdivision_id, permanent_po=po, permanent_ps=ps,
                  permanent_pincode=pin, epic_no=f"MNX{random.randint(1000000, 9999999)}" if age >= 18 else None,
                  household_id=hh.household_id, username=f"user{cid}" if registered else "",
                  password_hash="pbkdf2:demo" if registered else "",
                  type="portal_user" if registered else "golden_record_import", other_field1=rel)
    rows["citizen"].append(c)
    residing = max(date(since, 1, 1), dob)
    rows["gr"].append(GrResidence(citizen_id=cid, residing_date=residing))
    return c


def _documents(ids, c, age, missing, rows, household_has_land, is_earner):
    app_id = ids.next("app", 500000)
    rows["app"].append(EsApplicationSubmission(app_submission_id=app_id, citizen_id=c.citizen_id,
                                               mobile_number=c.mobile_number, full_name=c.full_name,
                                               father_name=c.father_name, gender=c.gender,
                                               date_of_birth=c.date_of_birth, type="profile",
                                               submitted_by="citizen"))
    wanted = ["photo", "id_proof"]
    if age >= 18:
        wanted.append("voter_id")
    if household_has_land:
        wanted.append("jamabandi_patta")
    if is_earner:
        wanted.append("income_proof")
    for d in wanted:
        if d in missing:
            continue
        rows["att"].append(EsAttachment(attachment_id=ids.next("att", 900000), app_submission_id=app_id,
                                        document_type=d, document_name=DOC_NAMES[d],
                                        file_name=f"{d}_{c.citizen_id}.pdf"))


def _certificate(ids, c, name, slno, issued, expiry, rows, office_id, income=None, occupation=None):
    rows["cert"].append(EsCertificateIssued(cert_issued_id=ids.next("cert", 700000), citizen_id=c.citizen_id,
                                            application_no=f"{random.randint(1, 9)}/{issued:%Y%m%d}{random.randint(100, 999)}",
                                            cert_name=name, cert_slno=slno, issued_by_office_id=office_id,
                                            issue_date=issued, expiry_date=expiry, status="Issued",
                                            username=c.full_name, applicant_occupation=occupation,
                                            yearly_income=str(income) if income else None,
                                            issued_by="Designated Officer (Demo)", issuer_designation="SDO"))


def build_population(subs: dict, demo_numbers: list[str]):
    random.seed(2026)
    ids = _Ids()
    rows = {k: [] for k in ("hh", "citizen", "gr", "app", "att", "inc", "prc", "cert")}
    today = date.today()
    fy_end = date(today.year + (1 if today.month > 3 else 0), 3, 31)
    sub_list = list(subs.values())
    count = 0
    while count < TARGET_RESIDENTS:
        sub = random.choice(sub_list)
        dname = list(GEOGRAPHY)[sub.district_id - 1]
        dcode, localities = GEOGRAPHY[dname]
        loc = random.choice(localities[sub.subdivision_name])
        hid = ids.next("hh", 0)
        hh = EsHousehold(household_id=hid, household_code=f"HH{dcode}{hid:05d}", house_no=str(random.randint(1, 250)),
                         census_year=2011, district_code=dcode, subdivision=sub.subdivision_name,
                         village_town_code=loc[3], address_line=loc[0])
        rows["hh"].append(hh)
        surname = random.choice(SURNAMES)
        since = random.choice(list(range(1965, 2006)) * 3 + list(range(2012, 2023)))
        has_land = random.random() < 0.85
        reg_rate = random.choice([0.5, 0.7, 0.9])

        head_age = random.randint(36, 68)
        head = _person(ids, hh, sub, loc, "head", "M", head_age, surname,
                       f"{surname} {_name('M')} Singh", f"{random.choice(SURNAMES)} {_name('F')} Devi",
                       random.random() < reg_rate, since, rows)
        spouse = _person(ids, hh, sub, loc, "spouse", "F", head_age - random.randint(2, 8),
                         random.choice(SURNAMES), f"{random.choice(SURNAMES)} {_name('M')} Singh",
                         f"{random.choice(SURNAMES)} {_name('F')} Devi", random.random() < reg_rate, since, rows)
        members = [(head, head_age, True), (spouse, head_age - 4, random.random() < 0.3)]
        for _ in range(random.randint(1, 3)):
            g = random.choice("MF")
            age = min(_age_child(), head_age - 20)
            child = _person(ids, hh, sub, loc, "son" if g == "M" else "daughter", g, age, surname,
                            head.full_name, spouse.full_name, random.random() < reg_rate, since, rows)
            members.append((child, age, False))

        occ, (lo, hi) = random.choice(OCCUPATIONS)
        income = round(random.randint(lo, hi), -3)
        for person, age, earner in members:
            missing = {d for d in DOC_NAMES if random.random() < 0.08}
            _documents(ids, person, age, missing, rows, has_land, earner and person is head)
            if person is head:
                rows["inc"].append(EsIncomeDetail(income_id=ids.next("inc", 300000), citizen_id=person.citizen_id,
                                                  occupation=occ, yearly_income=str(income)))
                r = random.random()
                if r < 0.30:      # valid income certificate for this financial year
                    _certificate(ids, person, "Income Certificate", f"INC/{today.year}/{random.randint(1000, 9999)}",
                                 today - timedelta(days=random.randint(10, 200)), fy_end, rows, sub.subdivision_id,
                                 income, occ)
                elif r < 0.45:    # expired income certificate
                    _certificate(ids, person, "Income Certificate", f"INC/{today.year - 2}/{random.randint(1000, 9999)}",
                                 date(today.year - 2, 6, 1), date(today.year - 1, 3, 31), rows, sub.subdivision_id,
                                 income, occ)
            has_prc = (age >= 19 and random.random() < 0.6) or (16 <= age <= 18 and random.random() < 0.15)
            if has_prc:
                _certificate(ids, person, "Permanent Resident Certificate", f"PRC/{random.randint(2015, today.year)}/"
                             f"{random.randint(1000, 9999)}", today - timedelta(days=random.randint(30, 3000)), None,
                             rows, sub.subdivision_id)
                rows["prc"].append(EsPrcDetail(prc_id=ids.next("prc", 400000), citizen_id=person.citizen_id,
                                               date_of_birth=person.date_of_birth, purpose="Admission",
                                               place_of_birth=loc[0], district_id=sub.district_id,
                                               residing_date=date(since, 1, 1)))
        count += len(members)

    # ---------- Five demo citizens, one per scenario ----------
    sub = next(s for s in sub_list if s.subdivision_name == "Lamphel")
    loc = GEOGRAPHY["Imphal West"][1]["Lamphel"][2]
    hid = ids.next("hh", 0)
    hh = EsHousehold(household_id=hid, household_code="FAMDEMO", house_no="94", census_year=2011,
                     district_code="IW", subdivision="Lamphel", village_town_code=loc[3], address_line=loc[0])
    rows["hh"].append(hh)
    father = "Ningthoujam Rajen Singh"
    demo = [
        # id, first, full name, gender, age, registered, missing docs, residing since, relation
        ("DEMO1", "Thoibi", "Laishram Thoibi Devi", "F", 17, True, set(), 1998, "daughter"),
        ("DEMO2", "Rajen", "Ningthoujam Rajen Singh", "M", 45, True, set(), 1990, "head"),
        ("DEMO3", "Linthoi", "Thokchom Linthoi Devi", "F", 17, False, set(), 2001, "daughter"),
        ("DEMO4", "Naoba", "Haobam Naoba Singh", "M", 17, True, {"jamabandi_patta"}, 1995, "son"),
        ("DEMO5", "Bijoy", "Oinam Bijoy Singh", "M", 17, True, set(), 2021, "son"),
    ]
    demo_rows = {}
    for (did, first, name, g, age, registered, missing, since, rel), num in zip(demo, demo_numbers):
        p = _person(ids, hh, sub, loc, rel, g, age, name.split()[0],
                    "Ningthoujam Ibomcha Singh" if did == "DEMO2" else father, "Ningthoujam Sanatombi Devi",
                    registered, since, rows, demo={"id": did, "first": first, "name": name})
        p.mobile_number = num[-10:]
        _documents(ids, p, age, missing, rows, True, did == "DEMO2")
        demo_rows[did] = p
    rows["inc"].append(EsIncomeDetail(income_id=ids.next("inc", 300000), citizen_id=demo_rows["DEMO2"].citizen_id,
                                      occupation="Shopkeeper", yearly_income="180000"))
    _certificate(ids, demo_rows["DEMO2"], "Income Certificate", "INC-2024-0042", date(today.year - 2, 4, 1),
                 date(today.year - 1, 3, 31), rows, sub.subdivision_id, 150000, "Shopkeeper")

    for key in ("hh", "citizen", "gr", "app", "att", "inc", "prc", "cert"):
        db.session.add_all(rows[key])
        db.session.flush()
    db.session.commit()
    return {"households": len(rows["hh"]), "citizens": len(rows["citizen"]), "attachments": len(rows["att"]),
            "certificates": len(rows["cert"])}
