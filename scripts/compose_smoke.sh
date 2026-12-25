#!/usr/bin/env bash
# Boots compose profiles and asserts the Phase 0 acceptance criteria end to end.
# Usage: scripts/compose_smoke.sh [--llmobs]   (expects pap-api:dev image to exist)
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || cp .env.example .env
# Hash embeddings: no model download, and the worker and the agent agree. Score every agent run.
export PAP_EMBEDDER=${PAP_EMBEDDER:-hash} PAP_ONLINE_JUDGE_SAMPLE_RATE=${PAP_ONLINE_JUDGE_SAMPLE_RATE:-1}
PROFILES=(--profile core --profile obs)
LLMOBS=0
if [ "${1:-}" = "--llmobs" ]; then PROFILES+=(--profile llmobs); LLMOBS=1; fi
C=(docker compose -f deploy/compose/docker-compose.yml --env-file .env "${PROFILES[@]}")

start=$(date +%s)
"${C[@]}" up -d --no-build --wait --wait-timeout 300
echo "BOOT_SECONDS=$(( $(date +%s) - start ))"

fail() { echo "SMOKE FAIL: $*"; "${C[@]}" logs --tail 50; exit 1; }

curl -fsS localhost:8000/healthz | grep -q '"ok"' || fail "/healthz"
curl -fsS localhost:8000/readyz | grep -q '"ready":true' || fail "/readyz"
for _ in $(seq 10); do curl -fsS localhost:8000/v1/ping >/dev/null; done

spans=0
for _ in $(seq 20); do
  spans=$(curl -fsS localhost:8888/metrics | awk '/^otelcol_receiver_accepted_spans_total/ {s+=$NF} END {print s+0}')
  [ "${spans%.*}" -gt 0 ] && break; sleep 2
done
[ "${spans%.*}" -gt 0 ] || fail "collector accepted no spans"
echo "COLLECTOR_ACCEPTED_SPANS=$spans"

curl -fsS localhost:9090/api/v1/targets | grep -q '"job":"pap-api"' || fail "prometheus target"
curl -fsS localhost:8003/readyz | grep -q '"ready":true' || fail "agent /readyz"
curl -fsS localhost:9090/api/v1/targets | grep -q '"job":"pap-agent"' || fail "prometheus agent target"
curl -fsS -u "admin:${GRAFANA_ADMIN_PASSWORD:-pap-dev-only}" localhost:3001/api/dashboards/uid/pap-api >/dev/null \
  || fail "grafana dashboard not provisioned"

curl -fsS localhost:9090/api/v1/rules | grep -q PapAnswerQualityDrift || fail "quality alert rules not loaded"
docker run --rm -v "$PWD/deploy/compose/prometheus:/r:ro" -w /r --entrypoint promtool prom/prometheus:v3.7.3 \
  test rules quality_test.yml || fail "alert rule tests"

# Phase 4: provider fallback (mock-flaky 503 -> mock) and streaming, through LiteLLM from the api.
"${C[@]}" exec -T api python - <<'PY' || fail "litellm fallback/stream"
import asyncio, os, httpx
from gateway.client import GatewayModel, StreamClient
url, key = os.environ["PAP_LLM_GATEWAY_URL"], os.environ["PAP_LLM_API_KEY"]
d = GatewayModel(url, key, name="mock-flaky").decide([{"role": "user", "content": "smoke"}], [])
assert d.text.startswith("mock answer"), d
v = GatewayModel(url, key, name="local-vllm").decide([{"role": "user", "content": "smoke"}], [])
assert v.text.startswith("mock answer"), v  # hosted_vllm route -> mock in compose
async def s():
    async with httpx.AsyncClient(base_url=url) as h:
        return [x async for x in StreamClient(h, key).stream("mock", [{"role": "user", "content": "a b"}])]
assert len(asyncio.run(s())) >= 2
r = httpx.post(f"{url}/key/generate", headers={"Authorization": f"Bearer {key}"}, json={})
assert r.status_code == 403, r.status_code
print("LITELLM_FALLBACK_OK=1 VLLM_ROUTE_OK=1 ADMIN_ROUTE_BLOCKED=1")
PY

if [ "$LLMOBS" = 1 ]; then
  for _ in $(seq 60); do curl -fsS localhost:3000/api/public/health >/dev/null 2>&1 && break; sleep 5; done
  curl -fsS localhost:3000/api/public/health | grep -q '"OK"' || fail "langfuse health"
  # Langfuse may still be migrating when the first spans arrive, so send fresh ones and poll.
  n=0
  for _ in $(seq 30); do
    curl -fsS localhost:8000/v1/ping >/dev/null
    n=$(curl -fsS -u pk-lf-pap-dev:sk-lf-pap-dev 'localhost:3000/api/public/v2/observations?limit=1' \
        | python3 -c 'import json,sys; print(len(json.load(sys.stdin).get("data", [])))' || echo 0)
    [ "$n" -gt 0 ] && break; sleep 5
  done
  [ "$n" -gt 0 ] || fail "no observations reached Langfuse"
  echo "LANGFUSE_OBSERVATIONS_OK=1"
  # ADR 015: scripted runs -> online scorer -> collector -> Langfuse -> failure clusters.
  "${C[@]}" exec -T api python - --otlp http://otel-collector:4318 --runs 12 \
    < scripts/online_eval_smoke.py || fail "online scorer"
  for _ in $(seq 30); do
    report=$(LANGFUSE_PUBLIC_KEY=pk-lf-pap-dev LANGFUSE_SECRET_KEY=sk-lf-pap-dev \
      python3 -m evals.online.report --tenant smoke --hours 1 || true)
    grep -q "12 runs, 8 flagged; judge: 8 of 12 unsupported" <<<"$report" && break; sleep 5
  done
  grep -q "12 runs, 8 flagged; judge: 8 of 12 unsupported" <<<"$report" || fail "online report: $report"
  echo "$report"
fi
echo "SMOKE OK"
