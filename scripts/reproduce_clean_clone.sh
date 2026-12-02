#!/usr/bin/env bash
# Clean-clone reproduction of the documented setup, isolated from any developer stack:
# its own directory, Docker Compose project, database port, API port and web port.
#
#   scripts/reproduce_clean_clone.sh [SOURCE] [WORK_DIR]
#
# SOURCE defaults to the GitHub repository; pass a local path to test unpushed commits.
# WORK_DIR defaults to a new temporary directory. Each step's exit code and duration are printed;
# full output goes to WORK_DIR/repro.log. No API keys are used. The database volume is removed at
# the end.
set -u
SRC=${1:-https://github.com/renandeocleciano/atlas_ai.git}
WORK=${2:-$(mktemp -d)}
LOG=$WORK/repro.log
DB_PORT=${REPRO_DB_PORT:-5446}
API_PORT=${REPRO_API_PORT:-8096}
WEB_PORT=${REPRO_WEB_PORT:-3096}
mkdir -p "$WORK" && : >"$LOG"
export COMPOSE_PROJECT_NAME=atlasrepro
export ATLAS_TEST_DATABASE_URL=postgresql+psycopg://atlas:atlas@localhost:$DB_PORT/atlas_test
export HF_HUB_DISABLE_TELEMETRY=1
FAILED=0

step() {  # step <name> <command...>
  local name=$1; shift
  local start; start=$(date +%s)
  echo "=== STEP $name: $*" >>"$LOG"
  ( "$@" ) >>"$LOG" 2>&1
  local rc=$?
  echo "=== RESULT $name rc=$rc seconds=$(( $(date +%s) - start ))" >>"$LOG"
  echo "$name rc=$rc seconds=$(( $(date +%s) - start ))"
  [ $rc -eq 0 ] || FAILED=1
  return $rc
}

echo "work directory: $WORK"
cd "$WORK" || exit 1
step clone git clone -q "$SRC" atlas_ai || exit 1
cd atlas_ai || exit 1
echo "commit: $(git rev-parse --short HEAD)" | tee -a "$LOG"
# The documented path: .env from .env.example. Only the database port is changed, to avoid clashes.
step env bash -c "cp .env.example .env && sed -i.bak 's#localhost:5442/atlas#localhost:$DB_PORT/atlas#' .env && echo ATLAS_DB_PORT=$DB_PORT >> .env"
step setup make setup
step up make up
step migrate make migrate
step seed make seed
step test make test
step lint make lint
step typecheck make typecheck
step evaluate make evaluate
step live_plan make evaluate-live-plan

uv run uvicorn atlas_api.main:app --host 127.0.0.1 --port "$API_PORT" >"$WORK/api.log" 2>&1 &
API=$!
uv run python -m investigation_worker >"$WORK/worker.log" 2>&1 &
WORKER=$!
for _ in $(seq 1 60); do curl -sf "localhost:$API_PORT/health" >/dev/null 2>&1 && break; sleep 1; done
step api_health curl -sf "localhost:$API_PORT/health"
step demo_investigation env API_PORT="$API_PORT" bash -c '
  id=$(curl -sf -X POST "localhost:$API_PORT/api/v1/investigations" -H "content-type: application/json" \
       -d "{\"incident_id\":\"inc_a_duplicate_payment\",\"variant\":\"multi_agent_rag\"}" \
       | python3 -c "import json,sys;print(json.load(sys.stdin)[\"id\"])")
  echo "investigation $id"
  for _ in $(seq 1 120); do
    s=$(curl -sf "localhost:$API_PORT/api/v1/investigations/$id" | python3 -c "import json,sys;print(json.load(sys.stdin)[\"status\"])")
    [ "$s" = completed ] && break; [ "$s" = failed ] && break; sleep 1
  done
  echo "status $s"
  curl -sf "localhost:$API_PORT/api/v1/investigations/$id" | python3 -c "
import json,sys; r=json.load(sys.stdin).get(\"report\") or {}
print(\"top hypothesis:\", (r.get(\"hypotheses\") or [{}])[0].get(\"code\"))
print(\"facts:\", len(r.get(\"confirmed_facts\") or []), \"citations:\", len(r.get(\"citations\") or []))"
  test "$s" = completed'
kill "$API" "$WORKER" 2>/dev/null

step web_build bash -c "cd apps/web && NEXT_PUBLIC_ATLAS_API_URL=http://localhost:$API_PORT pnpm build"
(cd apps/web && pnpm start -p "$WEB_PORT" >"$WORK/web.log" 2>&1) &
WEB=$!
for _ in $(seq 1 60); do curl -sf "localhost:$WEB_PORT/" >/dev/null 2>&1 && break; sleep 1; done
step web_pages env WEB_PORT="$WEB_PORT" bash -c '
  bad=0
  for p in / /incidents /investigations /evaluations /models /documents; do
    code=$(curl -s -o /dev/null -w "%{http_code}" "localhost:$WEB_PORT$p"); echo "$p $code"
    [ "$code" = 200 ] || bad=1
  done
  exit $bad'
pkill -f "next start -p $WEB_PORT" 2>/dev/null; kill "$WEB" 2>/dev/null

step down docker compose down -v
echo "log: $LOG"
exit $FAILED
