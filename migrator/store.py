"""SQLite run ledger. Three tables:
  runs    one row per run (mode, status, counts)
  rows    one row per source row per run (outcome, why)
  ledger  every CRM write a run made, with the previous values, so a run can be undone
  audit   append-only timeline of what happened and when
"""
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, mode TEXT, source TEXT, status TEXT, started_at TEXT, finished_at TEXT, summary TEXT, parent_run TEXT);
CREATE TABLE IF NOT EXISTS rows(run_id TEXT, legacy_id TEXT, outcome TEXT, detail TEXT, PRIMARY KEY(run_id, legacy_id));
CREATE TABLE IF NOT EXISTS ledger(run_id TEXT, seq INTEGER, legacy_id TEXT, otype TEXT, op TEXT, crm_id TEXT, before TEXT, after TEXT, status TEXT DEFAULT 'applied');
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, event TEXT, detail TEXT);
"""


def ts():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous=OFF")
        self.db.executescript(SCHEMA)
        self.seq = 0

    def audit(self, run_id, event, **detail):
        self.db.execute("INSERT INTO audit(ts,run_id,event,detail) VALUES(?,?,?,?)", (ts(), run_id, event, json.dumps(detail)))
        self.db.commit()

    def start_run(self, run_id, mode, source, parent=None):
        self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,NULL,NULL,?)", (run_id, mode, source, "running", ts(), parent))
        self.db.commit()
        self.audit(run_id, "run_started", mode=mode, source=source)

    def finish_run(self, run_id, status, summary):
        self.db.execute("UPDATE runs SET status=?, finished_at=?, summary=? WHERE run_id=?", (status, ts(), json.dumps(summary), run_id))
        self.db.commit()
        self.audit(run_id, "run_finished", status=status, **{k: v for k, v in summary.items() if isinstance(v, (int, str))})

    def add_row(self, run_id, legacy_id, outcome, **detail):
        self.db.execute("INSERT OR REPLACE INTO rows VALUES(?,?,?,?)", (run_id, legacy_id, outcome, json.dumps(detail)))
        self.db.commit()

    def add_ledger(self, run_id, legacy_id, otype, op, crm_id, before=None, after=None):
        self.seq += 1
        self.db.execute("INSERT INTO ledger(run_id,seq,legacy_id,otype,op,crm_id,before,after) VALUES(?,?,?,?,?,?,?,?)",
                        (run_id, self.seq, legacy_id, otype, op, crm_id, json.dumps(before), json.dumps(after)))
        self.db.commit()

    def run(self, run_id):
        r = self.db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return dict(r) if r else None

    def runs(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM runs ORDER BY started_at, rowid")]

    def rows(self, run_id):
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in self.db.execute("SELECT * FROM rows WHERE run_id=? ORDER BY legacy_id", (run_id,))]

    def ledger(self, run_id):
        return [dict(r) for r in self.db.execute("SELECT * FROM ledger WHERE run_id=? ORDER BY seq", (run_id,))]

    def audit_log(self, run_id):
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in self.db.execute("SELECT * FROM audit WHERE run_id=? ORDER BY id", (run_id,))]

    def mark_ledger(self, run_id, seq, status):
        self.db.execute("UPDATE ledger SET status=? WHERE run_id=? AND seq=?", (status, run_id, seq))
        self.db.commit()
