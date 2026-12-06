import json
from collections import Counter

from .conftest import SOURCE, MANIFEST


def outcomes(store, rid):
    return Counter(r["outcome"] for r in store.rows(rid))


def reasons(store, rid, outcome):
    return {r["legacy_id"] for r in store.rows(rid) if r["outcome"] == outcome}


def test_dry_run_writes_nothing_and_finds_every_planted_problem(make, http):
    m, store, _, _ = make()
    before = http.get("/_admin/stats").json()
    rid = m.migrate(SOURCE, dry_run=True)
    after = http.get("/_admin/stats").json()
    assert before["writes"] == after["writes"] and before["contacts"] == after["contacts"]
    planted = MANIFEST["planted"]
    assert reasons(store, rid, "skipped_invalid") == set(planted["missing_email"]) | set(planted["invalid_email"])
    assert reasons(store, rid, "skipped_duplicate") == set(planted["dup_email"])
    c = outcomes(store, rid)
    assert sum(c.values()) == MANIFEST["rows"]
    assert c["conflict"] >= 1 and c["created"] > 150
    planned_updates = [p for r in store.rows(rid) for p in r["detail"].get("plan", []) if p["op"] == "update"]
    assert len(planned_updates) >= 1     # stale companies already in the CRM get updated in place


def test_every_planted_warning_is_reported(make):
    m, store, _, _ = make()
    rid = m.migrate(SOURCE, dry_run=True)
    found = {}
    for r in store.rows(rid):
        for w in r["detail"].get("warnings", []):
            found.setdefault(w["code"], set()).add(r["legacy_id"])
    planted = MANIFEST["planted"]
    for code, key in [("unknown_country", "unknown_country"), ("blank_status", "blank_status"), ("bad_date", "bad_date")]:
        migratable = set(planted[key]) - set(planted["missing_email"]) - set(planted["invalid_email"]) - set(planted["dup_email"])
        assert migratable <= found[code], code
    # phone: planted bad phones on migratable rows are all caught (dups are skipped before warnings matter)
    bad = set(planted["bad_phone"]) - set(planted["missing_email"]) - set(planted["invalid_email"])
    assert bad <= found["bad_phone"]


def test_live_run_matches_dry_run_plan(make, http):
    m, store, _, _ = make()
    dry = m.migrate(SOURCE, dry_run=True)
    live = m.migrate(SOURCE, dry_run=False)
    assert outcomes(store, dry) == outcomes(store, live)
    stats = http.get("/_admin/stats").json()
    c = outcomes(store, live)
    reached_crm = c["created"] + c["updated"] + c["unchanged"] + c["conflict"]
    skipped = reasons(store, live, "skipped_invalid") | reasons(store, live, "skipped_duplicate")
    untouched_stale = len(set(MANIFEST["planted"]["stale_in_crm"]) & skipped)
    assert stats["companies"] == reached_crm + untouched_stale   # stale companies updated in place, never duplicated
    assert stats["associations"] > 0


def test_rerun_is_idempotent(make, http):
    m, store, _, _ = make()
    m.migrate(SOURCE, dry_run=False)
    n1 = http.get("/_admin/stats").json()
    rid = m.migrate(SOURCE, dry_run=False)
    n2 = http.get("/_admin/stats").json()
    assert (n1["contacts"], n1["companies"]) == (n2["contacts"], n2["companies"])
    c = outcomes(store, rid)
    assert c["created"] == 0 and c["updated"] == 0 and c["unchanged"] > 150


def test_conflicting_crm_contact_is_never_overwritten(make, http):
    m, store, _, _ = make()
    m.migrate(SOURCE, dry_run=False)
    dump = http.get("/_admin/dump").json()
    existing = [c for c in dump["contacts"] if c["properties"].get("firstname") == "Existing"]
    assert len(existing) >= 8 and all(c["properties"]["lastname"] == "Record" and "legacy_id" not in c["properties"] for c in existing)


def test_stale_company_is_updated_not_duplicated(make, http):
    m, store, _, _ = make()
    m.migrate(SOURCE, dry_run=False)
    dump = http.get("/_admin/dump").json()
    ids = Counter(c["properties"].get("legacy_id") for c in dump["companies"])
    assert max(ids.values()) == 1
    for lid in MANIFEST["planted"]["stale_in_crm"]:
        co = [c for c in dump["companies"] if c["properties"].get("legacy_id") == lid]
        if co:   # rows skipped for bad email never reach the CRM, so their stale company stays as it was
            assert co[0]["properties"]["name"] != co[0]["properties"]["name"].upper() or co[0]["properties"].get("domain") is not None


def test_survives_rate_limits_and_transient_errors(make, http):
    http.post("/_admin/faults", json={"rate_limit_every": 7, "fail_every": 11})
    m, store, client, _ = make()
    rid = m.migrate(SOURCE, dry_run=False)
    assert outcomes(store, rid)["failed"] == 0
    assert client.stats["retries"] > 10 and client.stats["rate_limited"] > 0 and client.stats["server_errors"] > 0
    http.post("/_admin/faults", json={"rate_limit_every": 0, "fail_every": 0})
    # same end state as a clean run
    m2, store2, _, _ = make()
    again = m2.migrate(SOURCE, dry_run=True)
    assert outcomes(store2, again)["created"] == 0 and outcomes(store2, again)["updated"] == 0


def test_circuit_breaker_aborts_when_api_is_down(make, http):
    http.post("/_admin/faults", json={"fail_next": 10_000})
    m, store, _, _ = make(max_attempts=2)
    m.abort_after = 3
    rid = m.migrate(SOURCE, dry_run=False)
    assert store.run(rid)["status"] == "aborted"
    c = outcomes(store, rid)
    assert c["failed"] == 3 and c["not_attempted"] > 100
    http.post("/_admin/faults", json={"fail_next": 0})


def test_partial_failure_is_recoverable_by_rerun(make, http):
    http.post("/_admin/faults", json={"fail_next": 10_000, "fail_path": "contacts"})
    m, store, _, _ = make(max_attempts=2)
    m.abort_after = 10_000
    bad = m.migrate(SOURCE, dry_run=False)
    assert outcomes(store, bad)["failed"] > 100        # companies went in, contacts did not
    http.post("/_admin/faults", json={"fail_next": 0, "fail_path": ""})
    fixed = m.migrate(SOURCE, dry_run=False)
    assert outcomes(store, fixed)["failed"] == 0
    dump = http.get("/_admin/dump").json()
    assert len(dump["contacts"]) > 150 and len(dump["assoc"]) > 150


def test_rollback_restores_the_starting_state(make, http):
    snapshot = http.get("/_admin/dump").json()
    m, store, _, _ = make()
    live = m.migrate(SOURCE, dry_run=False)
    assert http.get("/_admin/stats").json()["contacts"] > len(snapshot["contacts"])
    rb = m.rollback(live)
    after = http.get("/_admin/dump").json()
    strip = lambda d: sorted((o["id"], json.dumps(o["properties"], sort_keys=True)) for o in d)
    assert strip(after["contacts"]) == strip(snapshot["contacts"])
    assert strip(after["companies"]) == strip(snapshot["companies"])
    assert store.run(rb)["status"] == "completed"
    assert not [e for e in store.ledger(live) if e["status"] == "applied"]


def test_rollback_leaves_records_someone_edited_since(make, http):
    m, store, _, _ = make()
    live = m.migrate(SOURCE, dry_run=False)
    victim = next(e for e in store.ledger(live) if e["op"] == "create" and e["otype"] == "contacts")
    http.patch(f"/crm/v3/objects/contacts/{victim['crm_id']}", json={"properties": {"phone": "+15550001111"}})
    rb = m.rollback(live)
    assert http.get(f"/crm/v3/objects/contacts/{victim['crm_id']}").status_code == 200
    assert outcomes(store, rb)["left_in_place"] == 1


def test_rollback_twice_is_a_no_op_and_dry_run_cannot_be_rolled_back(make):
    m, store, _, _ = make()
    live = m.migrate(SOURCE, dry_run=False)
    m.rollback(live)
    second = m.rollback(live)
    assert sum(outcomes(store, second).values()) == 0
    dry = m.migrate(SOURCE, dry_run=True)
    try:
        m.rollback(dry)
        assert False
    except ValueError:
        pass


def test_audit_log_and_reports_render(make):
    from migrator.report import render_html, render_markdown
    m, store, _, _ = make()
    rid = m.migrate(SOURCE, dry_run=False)
    events = {a["event"] for a in store.audit_log(rid)}
    assert {"run_started", "created", "associated", "conflict", "run_finished"} <= events
    page = render_html(store, rid)
    assert "Live migration" in page and "Conflicts" in page and "<script>" in page
    assert "| Created |" in render_markdown(store, rid)
