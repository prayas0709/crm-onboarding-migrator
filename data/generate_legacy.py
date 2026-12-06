"""Generate a synthetic legacy customer export for the fictional client "Brightwave Dental Supply".

Deterministic (seeded). Every planted problem is written to data/manifest.json so tests and the
README can state exactly what the migrator is expected to catch. All names and numbers are fake.
Outputs:
  data/legacy_customers.csv   the old system export (what gets migrated)
  data/crm_preexisting.json   records already sitting in the new CRM sandbox before the migration
  data/manifest.json          ground truth for the planted problems
"""
import csv, json, random, re
from pathlib import Path

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")
SEED = 7
N = 240
OUT = Path(__file__).parent
FIRST = "Aarav Maya Liam Sofia Noah Ivy Kabir Zoe Ethan Nora Rohan Chloe Arjun Mia Leo Anika Jack Ruby Dev Lena Omar Tara Ben Isla Sam".split()
LAST = "Sharma Patel Nguyen Garcia Miller Rossi Khan Muller Silva Brown Iyer Kim Novak Dubois Okafor Singh Jones Costa".split()
COMPANY_A = "Bright Clear Summit Harbor Maple Pioneer Silver Cedar Northern Urban Vista Prime".split()
COMPANY_B = "Dental Smiles Clinic Care Orthodontics Family Dentistry Oral Health Studio".split()
COUNTRIES = [("US", ["USA", "United States", "U.S.", "US"]), ("GB", ["UK", "United Kingdom", "England"]),
             ("IN", ["India", "IN"]), ("DE", ["Germany", "Deutschland"]), ("CA", ["Canada"]), ("AU", ["Australia"])]
STATUS = ["A", "A", "A", "P", "C", "X"]


def phone_for(rng, cc, style):
    d = "".join(str(rng.randint(2, 9)) if i == 0 else str(rng.randint(0, 9)) for i in range(10))
    if cc == "US":
        return {0: f"({d[:3]}) {d[3:6]}-{d[6:]}", 1: f"{d[:3]}-{d[3:6]}-{d[6:]}", 2: f"+1 {d[:3]} {d[3:6]} {d[6:]}", 3: f"1{d}"}[style % 4]
    if cc == "IN":
        return {0: f"+91 {d[:5]} {d[5:]}", 1: d, 2: f"0091{d}", 3: f"+91-{d[:5]}-{d[5:]}"}[style % 4]
    prefix = {"GB": "+44", "DE": "+49", "CA": "+1", "AU": "+61"}[cc]
    return f"{prefix} {d[:3]} {d[3:6]} {d[6:]}"


def main():
    rng = random.Random(SEED)
    idx = list(range(N))
    rng.shuffle(idx)
    take = lambda k: set(idx.pop() for _ in range(k))
    planted = {
        "missing_email": take(10), "invalid_email": take(6), "dup_email": take(8),
        "bad_phone": take(12), "unknown_country": take(7), "blank_status": take(9),
        "bad_date": take(5), "conflict_in_crm": take(12), "stale_in_crm": take(10),
    }
    rows, used = [], {}
    for i in range(N):
        cc, names = COUNTRIES[rng.choice([0, 0, 0, 1, 2, 2, 3, 4, 5])]
        first, last = rng.choice(FIRST), rng.choice(LAST)
        company = f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)} {rng.randint(1, 99)}".replace("  ", " ")
        slug = "".join(c for c in company.lower() if c.isalnum())[:18]
        email = f"{first}.{last}{i}@{slug}.example".lower()
        if i in planted["missing_email"]: email = ""
        if i in planted["invalid_email"]: email = rng.choice([f"{first}.{last} at {slug}.example", f"{first}@@{slug}.example", f"{first}.{last}@{slug}"])
        if rng.random() < 0.3 and email and "@" in email and i not in planted["invalid_email"]: email = email.upper() if rng.random() < .5 else f" {email} "
        contact = f"{last}, {first}" if rng.random() < 0.4 else f"{first} {last}"
        phone = phone_for(rng, cc, rng.randint(0, 3))
        if i in planted["bad_phone"]: phone = rng.choice(["555-CALL", "12345", "n/a", "ext 22"])
        country = rng.choice(names)
        if i in planted["unknown_country"]: country = rng.choice(["Narnia", "Atlantis"])
        status = rng.choice(STATUS)
        if i in planted["blank_status"]: status = ""
        y, m, d = rng.randint(2014, 2024), rng.randint(1, 12), rng.randint(1, 28)
        created = rng.choice([f"{y}-{m:02d}-{d:02d}", f"{d:02d}/{m:02d}/{y}", f"{d} {['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][m-1]} {y}"])
        if i in planted["bad_date"]: created = rng.choice(["sometime in 2019", "00/00/0000"])
        rev = rng.choice([f"{rng.randint(50, 900) * 1000}", f"{rng.randint(1, 9)},{rng.randint(100, 999)},000", f"${rng.randint(1, 20)}.{rng.randint(1, 9)}M", f"{rng.randint(80, 700)}k", ""])
        rows.append({"cust_id": f"C{1000 + i}", "cust_name": company, "contact_name": contact, "email": email, "phone": phone,
                     "country": country, "status": status, "created": created, "annual_rev": rev,
                     "owner_code": rng.choice(["JM", "PS", "AL", "RK"])})
        used[i] = email.strip().lower()
    # duplicate emails: the later row copies an earlier valid row's email
    valid_earlier = [j for j in range(N) if j not in planted["missing_email"] | planted["invalid_email"] | planted["dup_email"]]
    dup_of = {}
    for i in sorted(planted["dup_email"]):
        src = rng.choice([j for j in valid_earlier if j < i] or [j for j in valid_earlier])
        if src > i:  # keep the original first in file order: swap roles
            i, src = src, i
        rows[i]["email"] = rows[src]["email"].strip().lower()
        dup_of[rows[i]["cust_id"]] = rows[src]["cust_id"]
    with open(OUT / "legacy_customers.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)

    pre = []
    for i in sorted(planted["conflict_in_crm"]):
        r = rows[i]
        em = r["email"].strip().lower()
        if not EMAIL_RE.match(em) or i in planted["dup_email"] or rows[i]["cust_id"] in dup_of.values(): continue
        pre.append({"type": "contacts", "properties": {"email": em, "firstname": "Existing", "lastname": "Record"}})
    for i in sorted(planted["stale_in_crm"]):
        r = rows[i]
        pre.append({"type": "companies", "properties": {"name": r["cust_name"].upper(), "legacy_id": r["cust_id"], "country": "US"}})
    (OUT / "crm_preexisting.json").write_text(json.dumps(pre, indent=1))
    manifest = {"seed": SEED, "rows": N,
                "planted": {**{k: sorted(rows[i]["cust_id"] for i in v) for k, v in planted.items() if k != "dup_email"}, "dup_email": sorted(dup_of)},
                "duplicate_email_of": dup_of,
                "preexisting_crm_records": len(pre)}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"wrote {N} rows, {len(pre)} pre-existing CRM records")


if __name__ == "__main__":
    main()
