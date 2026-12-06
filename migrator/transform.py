"""Row cleaning and mapping. Pure functions, no network, so every rule is unit-testable.

Two kinds of problem, handled differently on purpose:
  * issue   - the row cannot be migrated safely (no usable email). Row is skipped and reported.
  * warning - one field is bad but the row is still useful. Field is dropped and reported.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

MAPPING = json.loads((Path(__file__).with_name("mapping.json")).read_text())
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")
FREE_MAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com"}
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y")


@dataclass
class Result:
    legacy_id: str
    company: dict = field(default_factory=dict)
    contact: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)      # [{"code","detail"}]
    warnings: list = field(default_factory=list)    # [{"code","field","detail"}]

    @property
    def valid(self):
        return not self.issues


def norm_email(raw):
    e = (raw or "").strip().lower()
    if not e:
        return None, "missing_email"
    return (e, None) if EMAIL_RE.match(e) else (None, "invalid_email")


def company_name(raw):
    return re.sub(r"\s+", " ", (raw or "").strip())


def country_iso2(raw):
    key = (raw or "").strip().upper()
    if not key:
        return None
    return MAPPING["country_map"].get(key, False)   # False = unknown, None = blank


def person_name(raw, email):
    raw = re.sub(r"\s+", " ", (raw or "").strip())
    if not raw:
        return email.split("@")[0], "", True
    if "," in raw:
        last, first = [p.strip() for p in raw.split(",", 1)]
    elif " " in raw:
        first, last = raw.rsplit(" ", 1)
    else:
        first, last = raw, ""
    return first, last, False


def phone_e164(raw, country):
    """Returns E.164 string or None. Only well-understood shapes are accepted; guessing is worse than dropping."""
    s = (raw or "").strip()
    if not s:
        return None
    digits = re.sub(r"\D", "", s)
    if s.startswith("+"):
        ok = 8 <= len(digits) <= 15
        return "+" + digits if ok else None
    if digits.startswith("00") and 8 <= len(digits) - 2 <= 15:
        return "+" + digits[2:]
    if country in ("US", "CA"):
        if len(digits) == 10:
            return "+1" + digits
        if len(digits) == 11 and digits[0] == "1":
            return "+" + digits
    if country == "IN" and len(digits) == 10:
        return "+91" + digits
    return None


def money(raw):
    s = (raw or "").strip().lower().replace("$", "").replace(",", "")
    if not s:
        return None
    mult = 1
    if s.endswith("k"):
        mult, s = 1_000, s[:-1]
    elif s.endswith("m"):
        mult, s = 1_000_000, s[:-1]
    try:
        return str(int(round(float(s) * mult)))
    except ValueError:
        return False


def date_iso(raw):
    s = (raw or "").strip()
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return False


def transform_row(row):
    r = Result(legacy_id=(row.get("cust_id") or "").strip())
    if not r.legacy_id:
        r.issues.append({"code": "missing_id", "detail": "row has no cust_id"})
        return r
    email, code = norm_email(row.get("email"))
    if code:
        detail = {"missing_email": "no email address, nothing to match or contact on",
                  "invalid_email": f"email not valid: {(row.get('email') or '').strip()!r}"}[code]
        r.issues.append({"code": code, "detail": detail})
        return r
    warn = lambda code, fld, detail: r.warnings.append({"code": code, "field": fld, "detail": detail})

    country = country_iso2(row.get("country"))
    if country is False:
        warn("unknown_country", "country", f"unrecognised country {row.get('country')!r}, left empty")
        country = None
    first, last, fallback = person_name(row.get("contact_name"), email)
    if fallback:
        warn("missing_name", "contact_name", "no contact name, used the email prefix")
    status_raw = (row.get("status") or "").strip().upper()
    stage = MAPPING["status_map"].get(status_raw)
    if stage is None:
        warn("blank_status" if not status_raw else "unknown_status", "status",
             "no status in legacy system, set to lead" if not status_raw else f"unknown status {status_raw!r}, set to lead")
        stage = "lead"
    phone = phone_e164(row.get("phone"), country)
    if (row.get("phone") or "").strip() and not phone:
        warn("bad_phone", "phone", f"cannot read phone {(row.get('phone') or '').strip()!r}, dropped")
    created = date_iso(row.get("created"))
    if created is False:
        warn("bad_date", "created", f"cannot read date {(row.get('created') or '').strip()!r}, dropped")
        created = None
    rev = money(row.get("annual_rev"))
    if rev is False:
        warn("bad_revenue", "annual_rev", f"cannot read revenue {row.get('annual_rev')!r}, dropped")
        rev = None
    domain = email.split("@")[1]
    domain = None if domain in FREE_MAIL else domain

    company = {"legacy_id": r.legacy_id, "name": company_name(row.get("cust_name")), "country": country,
               "annualrevenue": rev, "domain": domain}
    contact = {"legacy_id": r.legacy_id, "email": email, "firstname": first, "lastname": last, "phone": phone,
               "lifecyclestage": stage, "legacy_created_date": created, "country": country}
    if not company["name"]:
        r.issues.append({"code": "missing_company", "detail": "no company name"})
    r.company = {k: v for k, v in company.items() if v}
    r.contact = {k: v for k, v in contact.items() if v}
    return r
