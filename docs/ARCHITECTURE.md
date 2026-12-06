# Architecture and decisions

```
legacy CSV --> transform (pure) --> engine --> CrmClient (retries) --> CRM API
                                       |
                                       +--> SQLite: runs, rows, ledger, audit --> HTML/Markdown report
```

## Decisions and why

**1. Match on `legacy_id`, not on email.**
Email is the thing most likely to be wrong or shared. A stable ID from the old system makes re-runs safe: look up by `legacy_id`, update if found, create if not. Email is used for one thing only, spotting a clash with a record we do not own.

**2. Conflicts are surfaced, never resolved by the tool.**
If the CRM already has a contact with this email but no `legacy_id`, a person typed it in. Overwriting loses their work; merging guesses. The row is marked *conflict* and left for the client to decide. 12 of 240 on the sample.

**3. Issues vs warnings.**
A row with no usable email cannot be contacted or matched, so it is skipped. A row with a bad phone is still a customer, so the phone is dropped and reported. Dropping beats guessing: a wrong phone number is worse than none. Each choice shows in the report with the reason.

**4. Dry run is the same code path as a live run.**
`dry_run` only gates the write calls. This keeps the preview honest. Test: dry and live produce identical outcome counts.

**5. Retry only what can succeed on retry.**
429/5xx and network errors back off and retry. 400/404/409 do not, since the same request will fail the same way. After 5 attempts the row is marked failed and the run continues. After 5 *rows* in a row fail, the run aborts, because that pattern means the API is down, not that the data is bad.

**6. Ledger first, undo later.**
Each write records the previous values in `ledger` in the same step. Rollback walks it in reverse: delete what we created, PATCH back what we changed. Before touching a record, it checks the record still holds the values we wrote. If not, a person has edited it since, so it is left in place and reported.

**7. Partial failure is normal.** A company can be written and its contact fail. Nothing is rolled back automatically. The next run sees the company already exists and finishes the contact. Test: contacts fail for a whole run, then a re-run completes everything.

**8. SQLite for state.** One file, easy to inspect with any SQL tool, enough for a single operator. A team would want Postgres.

**9. Reports are single HTML files.** No server, no network, can be attached to an email to the client.

## Mock CRM
`sandbox/server.py` is written to fail the way real APIs fail: validation 400s (bad email, non E.164 phone, enum values), 409 on duplicate email, 429 with `Retry-After`, 503s, and `/_admin/faults` to inject them on a schedule so failure handling is tested deterministically. It is a test double, and the README says so.

## What I would change at scale
Batch endpoints (100 records per call), concurrency with a shared rate limiter, a persistent job queue so a crashed process resumes, per-field mapping config the client can edit, and a review UI for conflicts.
