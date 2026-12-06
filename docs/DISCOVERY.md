# Client discovery: CRM onboarding (one page)

*Written as I would for a first call with a real client. The client here is fictional.*

**Goal in one sentence:** Move every active customer into the new CRM with no lost records, no duplicates and a way back.

## Questions I would ask before writing code
1. **What counts as a customer?** Active only, or lapsed too? Roughly how many?
2. **Who owns the data in the old system, and who can fix it?** Skipped rows need someone with authority to correct them.
3. **Is anyone already using the new CRM?** (Here: yes, 22 records were keyed in by hand.) What wins in a clash?
4. **What must never happen?** Typical answers: emailing a customer twice, losing an owner assignment, overwriting a manual edit.
5. **What else lives in the old system?** Deals, notes, files, history. Each is its own project.
6. **Freeze window.** Can we stop edits for a few hours? If not, we need a delta run.
7. **Rate limits and plan.** What API limits does their CRM tier have?
8. **Success test.** Who checks, and how? I suggest 10 sampled customers plus the counts in the report.

## Risks
| Risk | Plan |
|---|---|
| Bad source data | Dry run first, skipped rows reported with reasons |
| Duplicates | Match on legacy ID, flag email clashes, do not auto-merge |
| API outage mid-run | Retries, circuit breaker, safe re-run |
| Wrong mapping goes live | Ledger and rollback |
| Customer data in reports | Reports and DB kept inside the client's environment |

## Out of scope (v1)
Deals and activity history, ongoing two-way sync, deduplicating customers who appear under different emails.

## Timeline sketch
Week 1 discovery and mapping sign-off. Week 2 dry runs and fixes, live run in the agreed window, sign-off.
