"""A small stand-in for a CRM developer sandbox (HubSpot-style objects API).

It exists so the migrator can be run, tested and demoed with no vendor account. It mimics the
behaviours an integration must survive: bearer auth, validation errors (400), duplicate keys (409),
rate limiting (429 + Retry-After) and transient failures (503). Faults are injected on demand through
/_admin/faults so failure handling can be tested deterministically.

Swapping in a real sandbox means changing base URL, token and the endpoint paths in migrator/client.py.
"""
import re
import threading
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

TOKEN = "sandbox-token"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")
PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
STAGES = {"lead", "marketingqualifiedlead", "customer", "other"}
COUNTRIES = {"US", "GB", "IN", "DE", "CA", "AU"}
TYPES = ("contacts", "companies")


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.objects = {t: {} for t in TYPES}
        self.assoc = {}          # contact id -> company id
        self.next_id = 1000
        self.write_count = 0
        self.faults = {"rate_limit_every": 0, "fail_every": 0, "fail_next": 0, "fail_path": ""}
        self.counters = {"requests": 0, "429": 0, "503": 0, "writes": 0}

    def new_id(self):
        self.next_id += 1
        return str(self.next_id)


S = State()
app = FastAPI(title="CRM sandbox (mock)", version="1.0")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def err(status, category, message, headers=None):
    return JSONResponse({"status": "error", "category": category, "message": message}, status_code=status, headers=headers)


@app.middleware("http")
async def gate(request: Request, call_next):
    path = request.url.path
    if path.startswith("/_admin") or path == "/health":
        return await call_next(request)
    with S.lock:
        S.counters["requests"] += 1
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return err(401, "INVALID_AUTHENTICATION", "Bad or missing token")
        if request.method in ("POST", "PATCH", "DELETE") and "/search" not in path:
            S.write_count += 1
            f = S.faults
            if f["fail_next"] > 0 and (not f["fail_path"] or f["fail_path"] in path):
                f["fail_next"] -= 1
                S.counters["503"] += 1
                return err(503, "TEMPORARILY_UNAVAILABLE", "Injected outage")
            if f["rate_limit_every"] and S.write_count % f["rate_limit_every"] == 0:
                S.counters["429"] += 1
                return err(429, "RATE_LIMITS", "Too many requests", {"Retry-After": "0"})
            if f["fail_every"] and S.write_count % f["fail_every"] == 0:
                S.counters["503"] += 1
                return err(503, "TEMPORARILY_UNAVAILABLE", "Injected transient failure")
    return await call_next(request)


def validate(otype, props, partial=False):
    p = props
    if otype == "contacts":
        if not partial or "email" in p:
            if not EMAIL_RE.match(str(p.get("email", "")).lower()):
                return "email is invalid"
        if "phone" in p and p["phone"] and not PHONE_RE.match(p["phone"]):
            return "phone must be E.164 (+15551234567)"
        if "lifecyclestage" in p and p["lifecyclestage"] not in STAGES:
            return f"lifecyclestage must be one of {sorted(STAGES)}"
    else:
        if not partial and not p.get("name"):
            return "name is required"
    if "country" in p and p["country"] and p["country"] not in COUNTRIES:
        return f"country must be an ISO-2 code from {sorted(COUNTRIES)}"
    return None


def find_email(email, exclude=None):
    for oid, o in S.objects["contacts"].items():
        if oid != exclude and o["properties"].get("email", "").lower() == email.lower():
            return oid
    return None


def check(otype):
    if otype not in TYPES:
        raise HTTPException(404, "unknown object type")


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/crm/v3/objects/{otype}")
async def create(otype: str, request: Request):
    check(otype)
    body = await request.json()
    props = {k: str(v) for k, v in (body.get("properties") or {}).items() if v is not None}
    with S.lock:
        bad = validate(otype, props)
        if bad:
            return err(400, "VALIDATION_ERROR", bad)
        if otype == "contacts":
            dup = find_email(props["email"])
            if dup:
                return err(409, "CONFLICT", f"Contact already exists. Existing ID: {dup}")
            props["email"] = props["email"].lower()
        oid = S.new_id()
        S.objects[otype][oid] = {"id": oid, "properties": props, "createdAt": now(), "updatedAt": now()}
        S.counters["writes"] += 1
        return JSONResponse(S.objects[otype][oid], status_code=201)


@app.get("/crm/v3/objects/{otype}/{oid}")
def read(otype: str, oid: str):
    check(otype)
    o = S.objects[otype].get(oid)
    if not o:
        return err(404, "OBJECT_NOT_FOUND", f"{otype} {oid} not found")
    return {**o, "companyId": S.assoc.get(oid) if otype == "contacts" else None}


@app.patch("/crm/v3/objects/{otype}/{oid}")
async def update(otype: str, oid: str, request: Request):
    check(otype)
    body = await request.json()
    props = {k: ("" if v is None else str(v)) for k, v in (body.get("properties") or {}).items()}
    with S.lock:
        o = S.objects[otype].get(oid)
        if not o:
            return err(404, "OBJECT_NOT_FOUND", f"{otype} {oid} not found")
        clean = {k: v for k, v in props.items() if v != "" or k not in ("email", "name")}
        bad = validate(otype, {k: v for k, v in clean.items() if v != ""}, partial=True)
        if bad:
            return err(400, "VALIDATION_ERROR", bad)
        if otype == "contacts" and clean.get("email") and find_email(clean["email"], exclude=oid):
            return err(409, "CONFLICT", "Another contact already uses this email")
        o["properties"].update({k: v for k, v in clean.items() if v != ""})
        for k, v in clean.items():
            if v == "":
                o["properties"].pop(k, None)
        o["updatedAt"] = now()
        S.counters["writes"] += 1
        return o


@app.delete("/crm/v3/objects/{otype}/{oid}")
def delete(otype: str, oid: str):
    check(otype)
    with S.lock:
        if oid not in S.objects[otype]:
            return err(404, "OBJECT_NOT_FOUND", f"{otype} {oid} not found")
        del S.objects[otype][oid]
        for c, co in list(S.assoc.items()):
            if c == oid or co == oid:
                del S.assoc[c]
        S.counters["writes"] += 1
        return Response(status_code=204)


@app.post("/crm/v3/objects/{otype}/search")
async def search(otype: str, request: Request):
    check(otype)
    body = await request.json()
    prop, val = body.get("property"), str(body.get("value", "")).lower()
    with S.lock:
        hits = [o for o in S.objects[otype].values() if str(o["properties"].get(prop, "")).lower() == val]
    return {"total": len(hits), "results": hits[:10]}


@app.put("/crm/v3/objects/contacts/{cid}/associations/companies/{coid}")
def associate(cid: str, coid: str):
    with S.lock:
        if cid not in S.objects["contacts"] or coid not in S.objects["companies"]:
            return err(404, "OBJECT_NOT_FOUND", "contact or company not found")
        S.assoc[cid] = coid
        S.counters["writes"] += 1
    return {"contactId": cid, "companyId": coid}


# ---- admin / test helpers (not part of the CRM surface) ----
@app.post("/_admin/reset")
def admin_reset():
    with S.lock:
        S.reset()
    return {"ok": True}


@app.post("/_admin/faults")
async def admin_faults(request: Request):
    body = await request.json()
    with S.lock:
        S.faults.update({k: v for k, v in body.items() if k in S.faults})
        S.write_count = 0
        return S.faults


@app.post("/_admin/seed")
async def admin_seed(request: Request):
    """Load pre-existing CRM records. Bypasses validation on purpose (old data is already there)."""
    items = await request.json()
    with S.lock:
        for it in items:
            oid = S.new_id()
            S.objects[it["type"]][oid] = {"id": oid, "properties": it["properties"], "createdAt": now(), "updatedAt": now()}
    return {"seeded": len(items)}


@app.get("/_admin/stats")
def admin_stats():
    with S.lock:
        return {**S.counters, "contacts": len(S.objects["contacts"]), "companies": len(S.objects["companies"]),
                "associations": len(S.assoc)}


@app.get("/_admin/dump")
def admin_dump():
    with S.lock:
        return {"contacts": list(S.objects["contacts"].values()), "companies": list(S.objects["companies"].values()),
                "assoc": S.assoc}
