#!/usr/bin/env bash
# End-to-end demo against the local mock CRM: dry run -> live run under injected faults -> idempotent re-run -> rollback.
set -euo pipefail
cd "$(dirname "$0")/.."
export CRM_BASE_URL=http://127.0.0.1:8765 MIGRATION_DB=${MIGRATION_DB:-demo.db}
rm -f "$MIGRATION_DB"
python -m uvicorn sandbox.server:app --port 8765 --log-level warning & SERVER=$!
trap 'kill $SERVER 2>/dev/null' EXIT
for i in $(seq 30); do curl -sf $CRM_BASE_URL/health >/dev/null && break; sleep 0.2; done
post() { curl -s -X POST "$CRM_BASE_URL$1" -H 'content-type: application/json' -d "$2" >/dev/null; }
post /_admin/reset '{}'; post /_admin/seed "$(cat data/crm_preexisting.json)"
M="python -m migrator.cli --base-delay 0.05"
echo "== 1. DRY RUN (no writes)";            $M dry-run --source data/legacy_customers.csv
echo; echo "== 2. LIVE RUN with 1-in-9 rate limits and 1-in-13 server errors"
post /_admin/faults '{"rate_limit_every":9,"fail_every":13}'
$M run --source data/legacy_customers.csv
post /_admin/faults '{"rate_limit_every":0,"fail_every":0}'
RUN=$($M runs | awk '$2=="live"{print $1}' | tail -1)
echo; echo "== 3. RE-RUN (idempotent: nothing to create)"; $M run --source data/legacy_customers.csv || true
echo; echo "== 4. ROLLBACK of $RUN";            $M rollback --run-id "$RUN"
