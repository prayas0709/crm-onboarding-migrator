# Runbook: migrating customers to the new CRM

For the person running the migration. Time needed: about 15 minutes plus review.

## Before you start
- [ ] CRM token for the **target** account in `CRM_TOKEN`, base URL in `CRM_BASE_URL`.
- [ ] Fresh export saved as CSV with the columns in `data/legacy_customers.csv`.
- [ ] Ops lead agrees a freeze: nobody edits customers in either system during the run.
- [ ] A CRM export or backup of the target taken today.

## 1. Dry run (safe, writes nothing)
```
python -m migrator.cli dry-run --source <file>
```
Open the report in `reports/`. Check:
1. **Skipped** rows: send the list to the client to fix at the source.
2. **Conflicts**: ask the account owner, one by one: keep the CRM record, or let the migration take it over.
3. **Warnings**: dropped phones and dates are acceptable if the client agrees.
4. Total looks right: *created + updated + unchanged + conflicts + skipped = rows in file*.

Go / no-go: do not continue if skipped is above 10% of rows or you cannot explain the numbers.

## 2. Live run
```
python -m migrator.cli run --source <file>
```
Write down the run id. Exit code 0 is clean, 1 means failures or abort.

## 3. If something looks wrong

| Symptom | What it means | Do this |
|---|---|---|
| Status **Completed**, a few **Failed** rows | API kept failing for those rows | Wait 5 minutes, run again. Safe, it only does the missing work. |
| Status **Aborted**, many *not attempted* | 5 failed rows in a row, API probably down | Check the vendor status page, then run again when up. |
| Many **429** retries | Hitting rate limits | Fine, the tool waits. If the run is very slow, run outside business hours. |
| Wrong data went in (mapping mistake) | | Roll back (below), fix `transform.py`, dry run again. |
| 401 errors | Token wrong or expired | Fix `CRM_TOKEN`, re-run. Nothing was written. |

## 4. Rollback
```
python -m migrator.cli rollback --run-id <live run id>
```
Deletes records the run created, restores values it changed. Report shows three counts to read:
- **Deleted / Restored**: done.
- **Left in place**: someone edited the record since. Review by hand.
- **Already gone**: someone deleted it. Nothing to do.

Rollback applies to one live run. Dry runs cannot be rolled back (they wrote nothing). Rolling back twice does nothing the second time.

## 5. Sign-off
- [ ] Spot check 10 customers in the CRM against the report.
- [ ] Conflict list resolved or handed to the account owner.
- [ ] Report and `migration.db` saved with the project records. They contain customer data: store them like the CRM itself.

## Who to call
Fill in per client: ops lead, CRM admin, vendor support.
