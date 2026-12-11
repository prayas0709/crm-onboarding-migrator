"""Static HTML + Markdown report for a run. One self-contained file, no network, safe to email to a client."""
import html
import json

LABELS = {
    "created": ("Created", "#22c55e", "New records written to the CRM"),
    "updated": ("Updated", "#38bdf8", "Existing records brought in line"),
    "unchanged": ("Unchanged", "#94a3b8", "Already correct, nothing written"),
    "conflict": ("Conflicts", "#f59e0b", "Email already in CRM, needs a human"),
    "skipped_invalid": ("Skipped", "#f97316", "Unusable row, see reason"),
    "skipped_duplicate": ("Duplicates", "#a78bfa", "Same email as an earlier row"),
    "failed": ("Failed", "#ef4444", "API kept failing after retries"),
    "not_attempted": ("Not attempted", "#64748b", "Run aborted first"),
    "deleted": ("Deleted", "#22c55e", "Created records removed"),
    "restored": ("Restored", "#38bdf8", "Old values put back"),
    "left_in_place": ("Left in place", "#f59e0b", "Edited in CRM since, not touched"),
    "already_gone": ("Already gone", "#94a3b8", "Record no longer exists"),
}
WARN_TEXT = {"bad_phone": "Phone unreadable, dropped", "unknown_country": "Country not recognised", "blank_status": "No status, set to lead",
             "bad_date": "Date unreadable, dropped", "missing_name": "No contact name", "bad_revenue": "Revenue unreadable", "unknown_status": "Unknown status code"}
STATUS_STYLE = {"completed": ("#22c55e", "Completed"), "completed_with_failures": ("#f59e0b", "Completed with failures"),
                "aborted": ("#ef4444", "Aborted"), "running": ("#38bdf8", "Running")}
MODE_TITLE = {"dry": "Dry run", "live": "Live migration", "rollback": "Rollback"}
e = html.escape


def _reason(row):
    d = row["detail"]
    bits = [i["detail"] for i in d.get("issues", [])]
    if d.get("error"):
        bits.append(d["error"])
    if d.get("drifted_fields"):
        bits.append("changed in CRM: " + ", ".join(d["drifted_fields"]))
    return "; ".join(bits)


def render_html(store, run_id):
    run = store.run(run_id)
    summary = json.loads(run["summary"] or "{}")
    rows = store.rows(run_id)
    audit = store.audit_log(run_id)
    outcomes = summary.get("outcomes", {})
    total = max(sum(outcomes.values()), 1)
    scolor, slabel = STATUS_STYLE.get(run["status"], ("#94a3b8", run["status"]))
    title = MODE_TITLE.get(run["mode"], run["mode"])
    note = {"dry": "No changes were made to the CRM. This is what a live run would do.",
            "live": "Changes were written to the CRM. Every write is logged and can be undone with a rollback.",
            "rollback": f"Undoing run {summary.get('undoes', '')}. Records edited in the CRM since are left alone."}[run["mode"]]
    cards = "".join(
        f'<button class="card" data-f="{k}" style="--c:{LABELS[k][1]}"><b>{outcomes[k]}</b><span>{LABELS[k][0]}</span><i>{LABELS[k][2]}</i></button>'
        for k in LABELS if outcomes.get(k))
    seg = "".join(f'<span style="width:{outcomes[k] / total * 100:.2f}%;background:{LABELS[k][1]}" title="{LABELS[k][0]}: {outcomes[k]}"></span>' for k in LABELS if outcomes.get(k))
    warns = summary.get("warnings", {})
    warn_html = "".join(f'<li><b>{n}</b> {e(WARN_TEXT.get(c, c))}</li>' for c, n in sorted(warns.items(), key=lambda x: -x[1])) or "<li>None</li>"
    cl = summary.get("client", {})
    api_html = (f'<li><b>{cl.get("calls", 0)}</b> API calls</li><li><b>{cl.get("retries", 0)}</b> retries</li>'
                f'<li><b>{cl.get("rate_limited", 0)}</b> rate limited (429)</li><li><b>{cl.get("server_errors", 0)}</b> server errors (5xx)</li>')
    body_rows = []
    for r in rows:
        w = r["detail"].get("warnings", [])
        plan = r["detail"].get("plan", [])
        det = ""
        if plan:
            det += "<ul class='plan'>" + "".join(
                f"<li><code>{p['op']} {p['object']}</code> " + (", ".join(f"{e(k)}: {e(str(v['from']))} → {e(str(v['to']))}" for k, v in p.get("diff", {}).items()) if p["op"] == "update"
                                                              else e(", ".join(f"{k}={v}" for k, v in p.get("props", {}).items()))) + "</li>" for p in plan) + "</ul>"
        if w:
            det += "<ul class='warn'>" + "".join(f"<li>⚠ {e(x['detail'])}</li>" for x in w) + "</ul>"
        label = LABELS.get(r["outcome"], (r["outcome"], "#94a3b8", ""))
        body_rows.append(f'<tr data-o="{r["outcome"]}"><td><code>{e(r["legacy_id"])}</code></td>'
                         f'<td><span class="pill" style="--c:{label[1]}">{label[0]}</span></td><td>{e(_reason(r))}{det}</td></tr>')
    tl = "".join(f'<li><time>{e(a["ts"][11:19])}</time><b>{e(a["event"].replace("_", " "))}</b> '
                 f'<span>{e(", ".join(f"{k}={v}" for k, v in a["detail"].items())[:140])}</span></li>' for a in audit[:400])
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>{title} {e(run_id)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
:root{{color-scheme:dark}}*{{box-sizing:border-box}}body{{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;background:radial-gradient(1200px 500px at 10% -10%,#1e2a5a55,transparent),#0b1020;color:#e6e9f2}}
.wrap{{max-width:1120px;margin:0 auto;padding:32px 20px 60px}}h1{{font-size:28px;margin:0;letter-spacing:-.5px}}h2{{font-size:16px;margin:34px 0 12px;color:#9fb0d9;text-transform:uppercase;letter-spacing:1.2px}}
.top{{display:flex;gap:14px;align-items:center;flex-wrap:wrap}}.badge{{padding:4px 12px;border-radius:99px;background:{scolor}22;color:{scolor};font-weight:600;font-size:13px;border:1px solid {scolor}66}}
.sub{{color:#8b97b8;margin:6px 0 0}}.bar{{display:flex;height:14px;border-radius:99px;overflow:hidden;background:#1a2342;margin:22px 0 6px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-top:18px}}
.card{{all:unset;cursor:pointer;background:#131a33;border:1px solid #243058;border-top:3px solid var(--c);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:2px;transition:.15s}}
.card:hover,.card.on{{transform:translateY(-2px);background:#18214a;box-shadow:0 8px 24px #0006}}.card b{{font-size:30px;color:var(--c);line-height:1.1}}.card span{{font-weight:600}}.card i{{font-style:normal;font-size:12px;color:#8b97b8}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}@media(max-width:760px){{.grid2{{grid-template-columns:1fr}}}}
.box{{background:#131a33;border:1px solid #243058;border-radius:12px;padding:6px 18px}}.box ul{{list-style:none;padding:0;margin:10px 0}}.box li{{padding:4px 0;color:#c4cde6}}.box li b{{color:#fff;display:inline-block;min-width:34px}}
table{{width:100%;border-collapse:collapse;background:#131a33;border:1px solid #243058;border-radius:12px;overflow:hidden}}th{{text-align:left;font-size:12px;color:#8b97b8;text-transform:uppercase;letter-spacing:1px;padding:10px 14px;background:#0f1630}}
td{{padding:9px 14px;border-top:1px solid #1d2748;vertical-align:top;font-size:14px}}tr:hover td{{background:#171f40}}code{{background:#0b1020;padding:1px 6px;border-radius:5px;font-size:12.5px;color:#9fd0ff}}
.pill{{display:inline-block;padding:2px 10px;border-radius:99px;background:color-mix(in srgb,var(--c) 18%,transparent);color:var(--c);font-weight:600;font-size:12.5px;white-space:nowrap}}
.plan,.warn{{margin:6px 0 0;padding-left:0;list-style:none;font-size:13px;color:#9fb0d9}}.warn{{color:#fbbf6a}}
.tl{{list-style:none;padding:0;margin:0;max-height:340px;overflow:auto;background:#131a33;border:1px solid #243058;border-radius:12px;padding:8px 16px}}.tl li{{padding:5px 0;border-bottom:1px solid #1d2748;font-size:13px;color:#8b97b8}}.tl time{{color:#5f6c92;margin-right:10px;font-family:ui-monospace,monospace}}.tl b{{color:#e6e9f2;margin-right:8px}}
.hint{{color:#8b97b8;font-size:13px}}footer{{margin-top:40px;color:#5f6c92;font-size:12px}}@media (max-width:760px){{body{{padding:14px}}table{{display:block;overflow-x:auto;-webkit-overflow-scrolling:touch}}th,td{{font-size:12px;white-space:normal}}h1{{font-size:20px}}}}</style>
<div class="wrap"><div class="top"><h1>{title}</h1><span class="badge">{slabel}</span></div>
<p class="sub">Run <code>{e(run_id)}</code> · {e(run["started_at"].replace("T", " ")[:19])} UTC · source <code>{e(run["source"])}</code></p>
<p class="sub">{e(note)}</p>
<div class="bar">{seg}</div><div class="hint">{sum(outcomes.values())} items. Click a card to filter the table.</div>
<div class="cards">{cards}</div>
<div class="grid2"><div><h2>Data warnings</h2><div class="box"><ul>{warn_html}</ul></div></div>
<div><h2>API behaviour</h2><div class="box"><ul>{api_html}</ul></div></div></div>
<h2>Every row, with the reason</h2><table id="t"><thead><tr><th>Legacy ID</th><th>Outcome</th><th>What happened</th></tr></thead><tbody>{''.join(body_rows)}</tbody></table>
<h2>Audit log</h2><ul class="tl">{tl}</ul>
<footer>Synthetic data, mock CRM sandbox. Generated by crm-onboarding-migrator.</footer></div>
<script>const cs=document.querySelectorAll('.card'),rs=document.querySelectorAll('#t tbody tr');let cur=null;
cs.forEach(c=>c.onclick=()=>{{cur=cur===c.dataset.f?null:c.dataset.f;cs.forEach(x=>x.classList.toggle('on',x.dataset.f===cur));rs.forEach(r=>r.hidden=cur&&r.dataset.o!==cur)}})</script></html>"""


def render_markdown(store, run_id):
    run = store.run(run_id)
    s = json.loads(run["summary"] or "{}")
    lines = [f"# {MODE_TITLE.get(run['mode'])} `{run_id}`", "", f"Status: **{run['status']}**", "", "| Outcome | Count |", "|---|---|"]
    lines += [f"| {LABELS.get(k, (k,))[0]} | {v} |" for k, v in s.get("outcomes", {}).items()]
    if s.get("warnings"):
        lines += ["", "Warnings: " + ", ".join(f"{WARN_TEXT.get(k, k)} ({v})" for k, v in s["warnings"].items())]
    return "\n".join(lines) + "\n"
