#!/usr/bin/env bash
# The whole product once, over real services: a document goes in through S3, the api and the ingest
# worker; a question goes to the agent service with a Keycloak token; the cited answer survives a
# restart; the live verdict reaches Prometheus. Run after compose_smoke.sh and keycloak_smoke.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
C=(docker compose -f deploy/compose/docker-compose.yml --env-file .env --profile core --profile obs --profile auth)
KC=http://localhost:8080/realms/pap/protocol/openid-connect/token
token() {
  curl -fsS -d grant_type=client_credentials -d client_id=pap-demo -d client_secret=pap-dev-only-secret \
    ${1:+-d "scope=$1"} "$KC" | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
run() {  # in the worker: it has the S3 credentials and reaches both services
  "${C[@]}" exec -T -e API_TOKEN="$(token)" -e AGENT_TOKEN="$(token pap:agent)" "$@"
}
out=$(run ingest-worker python - ask < scripts/agent_smoke.py)
echo "$out"
task=$(sed -n 's/^TASK_ID=//p' <<<"$out")
[ -n "$task" ] || { echo "FAIL: no task id"; exit 1; }

# Read the verdict before the restart: the counters start again at 0 in a new process.
for _ in $(seq 20); do
  n=$(curl -fsS -G localhost:9090/api/v1/query \
    --data-urlencode 'query=sum(pap_online_judge_total{job="pap-agent",label="supported"})' \
    | python3 -c 'import json,sys; r=json.load(sys.stdin)["data"]["result"]; print(int(float(r[0]["value"][1])) if r else 0)')
  [ "$n" -gt 0 ] && break; sleep 2
done
[ "$n" -gt 0 ] || { echo "FAIL: no live verdict in Prometheus"; exit 1; }

"${C[@]}" restart agent
for _ in $(seq 60); do curl -fsS localhost:8003/readyz >/dev/null 2>&1 && break; sleep 1; done
run -e TASK_ID="$task" ingest-worker python - get < scripts/agent_smoke.py
echo "PASS agent smoke: cited answer, survives a restart, LIVE_VERDICTS=$n"
