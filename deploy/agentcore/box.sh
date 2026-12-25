#!/usr/bin/env bash
# Runs on the two EC2 boxes of the AgentCore comparison (through SSM), or on one laptop to rehearse.
#   deps   Postgres, PgBouncer, Redis and the mock model      (deps box)
#   keys   token key pair; the private key never leaves here  (deps box)
#   seed   200 synthetic documents                            (deps box)
#   agent  the self-hosted arm                                (agent box)
#   cpu    CPU seconds used so far by the self-hosted arm     (agent box)
#   bench  the load client                                    (deps box)
# Needs IMAGE, DEPS_IP, DB_PASSWORD and ISSUER. All data is synthetic.
set -euo pipefail
W=${PAP_WORK:-/opt/pap}
EMBEDDER=${EMBEDDER:-fastembed}
DSN="postgresql://pap:$DB_PASSWORD@$DEPS_IP:6432/pap"
client() {
  docker run --rm -i --network host --user 0 -v "$W:/w" -e PAP_DATABASE_URL="$DSN" \
    -e PAP_EMBEDDER="$EMBEDDER" -e ISSUER="$ISSUER" "$IMAGE" python /w/bench_agentcore.py "$@"
}
case "$1" in
  deps)
    docker run -d --name pg --network host -e POSTGRES_USER=pap -e POSTGRES_DB=pap \
      -e POSTGRES_PASSWORD="$DB_PASSWORD" pgvector/pgvector:0.8.6-pg17
    for _ in $(seq 60); do docker exec pg pg_isready -h 127.0.0.1 -U pap && break; sleep 1; done
    docker run -d --name pgb --network host -e DB_HOST=127.0.0.1 -e DB_USER=pap -e DB_NAME=pap \
      -e DB_PASSWORD="$DB_PASSWORD" -e POOL_MODE=transaction -e AUTH_TYPE=scram-sha-256 \
      -e LISTEN_PORT=6432 -e MAX_CLIENT_CONN=500 -e DEFAULT_POOL_SIZE=20 edoburu/pgbouncer:v1.24.1-p1
    docker run -d --name redis --network host redis:7.4-alpine redis-server --save "" \
      --appendonly no --protected-mode no
    docker run -d --name llm --network host -e MOCK_LATENCY_S="${MOCK_LATENCY_S:-0.2}" "$IMAGE" \
      uvicorn gateway.mock_llm:app --host 0.0.0.0 --port 8010 ;;
  keys) client keys ;;
  seed) client seed ;;
  agent)
    # The same settings as the AgentCore arm, from the same function (scripts/agentcore.py).
    docker run -d --name agent --network host --cpus 2 --env-file "$W/agent.env" "$IMAGE"
    for _ in $(seq 90); do curl -fsS localhost:8003/ping && exit 0; sleep 1; done
    docker logs --tail 40 agent; exit 1 ;;
  cpu)
    pid=$(docker inspect -f '{{.State.Pid}}' agent)
    awk -v hz="$(getconf CLK_TCK)" '{sub(/^.*\) /,""); printf "SELF_CPU_S=%.2f\n", ($12+$13)/hz}' "/proc/$pid/stat" ;;
  bench) shift; client run "$@" ;;
  *) echo "unknown step $1" >&2; exit 2 ;;
esac
