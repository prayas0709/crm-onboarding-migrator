"""Migration engine: dry run, live run, rollback.

Design rules (see docs/ARCHITECTURE.md):
  1. Idempotent. Records are matched on a legacy_id property, so re-running never duplicates.
  2. Dry run does every read and no write, and reports the exact diff it would apply.
  3. Never overwrite a CRM record we did not create: an email that already belongs to a contact
     without our legacy_id is a conflict for a human to settle.
  4. Every write is logged with the values it replaced, so a run can be undone.
  5. One bad row never stops the run, but a broken API does: N failed rows in a row aborts it.
"""
import csv
import uuid
from collections import Counter

from .client import ApiError
from .transform import transform_row

OUTCOMES = ("created", "updated", "unchanged", "conflict", "skipped_invalid", "skipped_duplicate", "failed", "not_attempted")


def read_source(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def diff(desired, current):
    return {k: {"from": current.get(k), "to": v} for k, v in desired.items() if str(current.get(k, "")) != str(v)}


class Migrator:
    def __init__(self, client, store, abort_after=5):
        self.c, self.store, self.abort_after = client, store, abort_after

    # ------------------------------------------------------------------ migrate
    def migrate(self, source, dry_run=True, run_id=None):
        run_id = run_id or f"{'dry' if dry_run else 'run'}-{uuid.uuid4().hex[:8]}"
        st = self.store
        st.start_run(run_id, "dry" if dry_run else "live", str(source))
        self.c.on_event = lambda kind, d: st.audit(run_id, kind, **d)
        rows = read_source(source)
        seen_email, counts, warn_counts = {}, Counter(), Counter()
        consecutive_fail, aborted = 0, False
        for i, raw in enumerate(rows):
            lid = (raw.get("cust_id") or f"row{i + 2}").strip()
            if aborted:
                st.add_row(run_id, lid, "not_attempted", reason="run aborted before this row")
                counts["not_attempted"] += 1
                continue
            res = transform_row(raw)
            for w in res.warnings:
                warn_counts[w["code"]] += 1
            if res.valid:
                email = res.contact["email"]
                if email in seen_email:
                    st.add_row(run_id, lid, "skipped_duplicate", issues=[{"code": "duplicate_email", "detail": f"same email as {seen_email[email]}, which was migrated first"}], warnings=res.warnings)
                    counts["skipped_duplicate"] += 1
                    continue
                seen_email[email] = lid
            if not res.valid:
                st.add_row(run_id, lid, "skipped_invalid", issues=res.issues, warnings=res.warnings)
                counts["skipped_invalid"] += 1
                continue
            try:
                outcome, detail = self._apply(run_id, res, dry_run)
                consecutive_fail = 0
            except ApiError as exc:
                outcome, detail = "failed", {"error": str(exc), "attempts": exc.attempts}
                consecutive_fail += 1
                st.audit(run_id, "row_failed", legacy_id=lid, error=str(exc))
                if consecutive_fail >= self.abort_after:
                    aborted = True
                    st.audit(run_id, "circuit_open", after_consecutive_failures=consecutive_fail)
            detail["warnings"] = res.warnings
            st.add_row(run_id, lid, outcome, **detail)
            counts[outcome] += 1
        summary = {"total_rows": len(rows), "outcomes": dict(counts), "warnings": dict(warn_counts),
                   "client": dict(self.c.stats), "dry_run": dry_run}
        status = "aborted" if aborted else ("completed_with_failures" if counts["failed"] else "completed")
        st.finish_run(run_id, status, summary)
        return run_id

    def _upsert(self, run_id, lid, otype, props, dry_run, plan):
        """Create or update one object matched on legacy_id. Returns (crm_id, op)."""
        found = self.c.find(otype, "legacy_id", lid)
        if found:
            cur = found[0]
            d = diff(props, cur["properties"])
            if not d:
                return cur["id"], "unchanged"
            plan.append({"object": otype, "op": "update", "diff": d})
            if not dry_run:
                self.c.update(otype, cur["id"], props)
                self.store.add_ledger(run_id, lid, otype, "update", cur["id"],
                                      before={k: (v["from"] or "") for k, v in d.items()}, after={k: v["to"] for k, v in d.items()})
                self.store.audit(run_id, "updated", object=otype, crm_id=cur["id"], legacy_id=lid, fields=sorted(d))
            return cur["id"], "update"
        plan.append({"object": otype, "op": "create", "props": props})
        if dry_run:
            return None, "create"
        made = self.c.create(otype, props)
        self.store.add_ledger(run_id, lid, otype, "create", made["id"], after=props)
        self.store.audit(run_id, "created", object=otype, crm_id=made["id"], legacy_id=lid)
        return made["id"], "create"

    def _apply(self, run_id, res, dry_run):
        lid, plan = res.legacy_id, []
        company_id, c_op = self._upsert(run_id, lid, "companies", res.company, dry_run, plan)
        # contact: conflict check on email before we try to write
        if not self.c.find("contacts", "legacy_id", lid):
            same_email = self.c.find("contacts", "email", res.contact["email"])
            if same_email:
                self.store.audit(run_id, "conflict", legacy_id=lid, email=res.contact["email"], crm_id=same_email[0]["id"])
                return "conflict", {"plan": plan, "issues": [{"code": "email_exists_in_crm", "detail": f"contact {same_email[0]['id']} already has this email and no legacy_id. Not overwritten, needs a human decision."}], "crm_contact_id": same_email[0]["id"]}
        try:
            contact_id, k_op = self._upsert(run_id, lid, "contacts", res.contact, dry_run, plan)
        except ApiError as exc:
            if exc.status == 409:   # lost a race with another writer
                return "conflict", {"plan": plan, "issues": [{"code": "email_exists_in_crm", "detail": exc.message}]}
            raise
        if not dry_run and contact_id and company_id and (k_op in ("create", "update") or c_op == "create"):
            self.c.associate(contact_id, company_id)
            self.store.audit(run_id, "associated", contact=contact_id, company=company_id, legacy_id=lid)
        ops = {c_op, k_op}
        outcome = "created" if "create" in ops else "updated" if "update" in ops else "unchanged"
        return outcome, {"plan": plan, "crm_company_id": company_id, "crm_contact_id": contact_id}

    # ------------------------------------------------------------------ rollback
    def rollback(self, target_run):
        st = self.store
        target = st.run(target_run)
        if not target:
            raise ValueError(f"unknown run {target_run}")
        if target["mode"] != "live":
            raise ValueError("only live runs can be rolled back (a dry run writes nothing)")
        entries = [e for e in st.ledger(target_run) if e["status"] == "applied"]
        run_id = f"rollback-{uuid.uuid4().hex[:8]}"
        st.start_run(run_id, "rollback", f"undo {target_run}", parent=target_run)
        self.c.on_event = lambda kind, d: st.audit(run_id, kind, **d)
        counts = Counter()
        import json as _json
        for e in reversed(entries):
            before, after = _json.loads(e["before"] or "null"), _json.loads(e["after"] or "null")
            try:
                try:
                    cur = self.c.get(e["otype"], e["crm_id"])["properties"]
                except ApiError as exc:
                    if exc.status != 404:
                        raise
                    st.mark_ledger(target_run, e["seq"], "already_gone")
                    st.add_row(run_id, f"{e['legacy_id']}:{e['otype']}", "already_gone", op=e["op"], crm_id=e["crm_id"])
                    counts["already_gone"] += 1
                    continue
                drift = {k: cur.get(k) for k, v in after.items() if str(cur.get(k, "")) != str(v)}
                if drift:
                    st.mark_ledger(target_run, e["seq"], "drifted")
                    st.audit(run_id, "left_in_place", crm_id=e["crm_id"], reason="edited in CRM after the migration", fields=sorted(drift))
                    st.add_row(run_id, f"{e['legacy_id']}:{e['otype']}", "left_in_place", op=e["op"], crm_id=e["crm_id"], drifted_fields=sorted(drift))
                    counts["left_in_place"] += 1
                    continue
                if e["op"] == "create":
                    self.c.delete(e["otype"], e["crm_id"])
                    verb = "deleted"
                else:
                    self.c.update(e["otype"], e["crm_id"], before)
                    verb = "restored"
                st.mark_ledger(target_run, e["seq"], "rolled_back")
                st.audit(run_id, verb, object=e["otype"], crm_id=e["crm_id"], legacy_id=e["legacy_id"])
                st.add_row(run_id, f"{e['legacy_id']}:{e['otype']}", verb, op=e["op"], crm_id=e["crm_id"])
                counts[verb] += 1
            except ApiError as exc:
                st.add_row(run_id, f"{e['legacy_id']}:{e['otype']}", "failed", op=e["op"], crm_id=e["crm_id"], error=str(exc))
                counts["failed"] += 1
        summary = {"undoes": target_run, "outcomes": dict(counts), "client": dict(self.c.stats), "total_rows": len(entries)}
        st.finish_run(run_id, "completed_with_failures" if counts["failed"] else "completed", summary)
        return run_id
