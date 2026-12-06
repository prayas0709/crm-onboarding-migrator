# CRM onboarding migrator

A safe way to move a client's customers from an old system into a new CRM: **dry run, retries, rollback and an audit log**, plus a runbook an ops team can follow at 2am.

> **Portfolio project, synthetic data.** The client (Brightwave Dental Supply), the 240 customer rows and the problems in them are invented by `data/generate_legacy.py`. The CRM is a **local mock** of a HubSpot-style objects API (`sandbox/server.py`), not a real HubSpot or Salesforce sandbox. See [Limits](#limits-read-this-before-the-interview).

![Live migration report](docs/live-run-report.png)

## Live reports (click to view)

Hosted on GitHub Pages - the four runs from `make demo`, exactly as generated:

- [Dry run](https://prayas0709.github.io/crm-onboarding-migrator/reports/sample-1-dry-run.html) - all reads, zero writes, the exact diff each row would produce
- [Live run under injected faults](https://prayas0709.github.io/crm-onboarding-migrator/reports/sample-2-live-run-under-faults.html) - 1-in-9 writes rate limited, 1-in-13 server errors, 91 retries, 0 failed rows
- [Idempotent re-run](https://prayas0709.github.io/crm-onboarding-migrator/reports/sample-3-idempotent-rerun.html) - 204 unchanged, 0 created
- [Rollback](https://prayas0709.github.io/crm-onboarding-migrator/reports/sample-4-rollback.html) - CRM restored to its exact starting state

## The client problem

Brightwave is retiring a 10-year-old customer database and moving to a new CRM. The export is messy: phones in six formats, three date formats, missing and malformed emails, duplicate customers, free-text countries. Some customers were already keyed into the new CRM by hand. The sales team cannot lose a customer, double-contact one, or have the CRM data silently overwritten. If something goes wrong halfway, they need to undo it.

## What I built

| Capability | How it works | Proof |
|---|---|---|
| **Dry run** | Does all reads, zero writes, and reports the exact diff each row would produce | `test_dry_run_writes_nothing_...` compares CRM write counters before and after |
| **Field mapping and cleaning** | Pure functions: emails, names (`Last, First`), phones to E.164, 3 date formats, `$1.2M` / `450k` revenue, country names to ISO codes, status codes to lifecycle stages | `tests/test_transform.py` (20 cases) |
| **Two kinds of bad data** | *Issue* = row unusable (no valid email), skipped and reported. *Warning* = one field bad, field dropped, row still migrates | planted-problem recall tests |
| **Idempotent** | Records matched on a `legacy_id` property, so a re-run creates nothing twice | `test_rerun_is_idempotent` |
| **Conflict protection** | An email that already belongs to a CRM contact we did not create is never overwritten. Row marked *conflict* for a human | `test_conflicting_crm_contact_is_never_overwritten` |
| **Retries** | Exponential backoff with jitter, honours `Retry-After`. Retries 429/502/503/504 and network errors. Never retries 400/404/409 | `tests/test_client.py` |
| **Circuit breaker** | 5 failed rows in a row aborts the run and marks the rest *not attempted* instead of hammering a down API | `test_circuit_breaker_...` |
| **Partial failure recovery** | Company written but contact failed? Re-run finishes the job | `test_partial_failure_is_recoverable_by_rerun` |
| **Rollback** | Every write is ledgered with the values it replaced. Rollback deletes what we created and restores what we changed, in reverse order | `test_rollback_restores_the_starting_state` compares full CRM state before and after |
| **Drift-safe rollback** | If someone edited a record in the CRM after the migration, rollback leaves it alone and says so | `test_rollback_leaves_records_someone_edited_since` |
| **Audit log + report** | SQLite audit trail, and a self-contained HTML report per run (click a KPI card to filter rows) | `docs/*.png`, `reports/sample-*.html` |

## Try it (2 minutes)

```bash
pip install -r requirements.txt
make test      # 40 tests
make demo      # starts the mock CRM, then: dry run, live run under injected faults, re-run, rollback
open reports/sample-2-live-run-under-faults.html
```

Or step by step (mock CRM running with `uvicorn sandbox.server:app --port 8765`):

```bash
python -m migrator.cli dry-run  --source data/legacy_customers.csv
python -m migrator.cli run      --source data/legacy_customers.csv
python -m migrator.cli rollback --run-id <run id>
```

## Results on the sample data (from `make demo`)

| | |
|---|---|
| Source rows | 240 |
| Migrated (company + contact + link) | 204 |
| Skipped, unusable (10 missing email, 6 malformed) | 16 |
| Skipped, duplicate email of an earlier row | 8 |
| Conflicts with contacts already in the CRM | 12 |
| Field warnings (phone 14, no status 9, country 7, date 5) | 35 |
| Live run under faults (1-in-9 writes rate limited, 1-in-13 server errors) | 91 retries, **0 failed rows** |
| Re-run | 204 unchanged, 0 created |
| Rollback | 410 deleted, 10 restored, CRM identical to its starting state |

The generator writes `data/manifest.json` listing every planted problem, and tests assert the migrator catches all of them. (14 phone warnings vs 12 planted: two rows with an unrecognised country also lost a 10-digit phone, because without a country there is no safe prefix to add.)

## Repo map

```
migrator/    transform.py (rules)  client.py (retries)  engine.py (dry run, run, rollback)
             store.py (ledger + audit)  report.py  cli.py  mapping.json
sandbox/     server.py  mock CRM with auth, validation, 409s, 429s, 503s and fault injection
data/        generate_legacy.py  legacy_customers.csv  crm_preexisting.json  manifest.json
tests/       40 tests, run in about a minute
docs/        ARCHITECTURE.md  RUNBOOK.md  DISCOVERY.md  screenshots
reports/     one sample report per demo step
```

Start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the decisions and trade-offs, [docs/RUNBOOK.md](docs/RUNBOOK.md) for the ops procedure, and [docs/DISCOVERY.md](docs/DISCOVERY.md) for the questions I would ask a real client first.

## Limits (read this before the interview)

- **The CRM is a mock I wrote.** It copies the shape of HubSpot's CRM v3 objects API (paths, `properties`, 409/429 behaviour) but is not HubSpot. Pointing at a real sandbox means changing `client.py` paths, auth and property names, and handling things the mock skips: pagination, batch endpoints, API daily limits, custom property creation and real OAuth.
- **One object pair only.** Companies and contacts with one association. No deals, notes, activity history or attachments.
- **Sequential, one call at a time.** Fine for thousands of rows, too slow for millions. The next step is the vendor's batch endpoints.
- **Rollback is best effort by design.** It protects records edited after the migration, but it cannot restore anything the CRM itself changed (workflows, merges, enrichment).
- **No PII controls beyond the synthetic data.** A real run needs access control on `migration.db`, which holds before/after values.
- Phone rules cover the countries in this sample only.
