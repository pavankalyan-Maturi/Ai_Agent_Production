#!/usr/bin/env bash
# The AgentCore comparison, start to numbers (ADR 017, docs/runbooks/agentcore.md). Billing starts
# here, about $0.26 an hour. Always run scripts/agentcore_destroy.sh the same day.
set -euo pipefail
cd "$(dirname "$0")/.."
[ "${BURST_CONFIRM:-}" = yes ] || { echo "This creates billed AWS resources. Set BURST_CONFIRM=yes" >&2; exit 1; }
: "${TF_VAR_alert_email:?}" "${TF_VAR_expires_on:?}"
export AWS_PAGER="" AWS_REGION=us-east-1
for t in aws terraform docker uv openssl; do command -v "$t" >/dev/null || { echo "missing: $t" >&2; exit 1; }; done
who=$(aws sts get-caller-identity --query Arn --output text)
case "$who" in *:root) echo "use an IAM user, not root" >&2; exit 1 ;; esac

TF=(terraform -chdir=deploy/terraform/agentcore)
"${TF[@]}" init -input=false >/dev/null
"${TF[@]}" apply -input=false -auto-approve
o() { "${TF[@]}" output -raw "$1"; }

ECR=$(o ecr) BUCKET=$(o bucket) ISSUER=$(o issuer) DEPS_IP=$(o deps_ip)
DEPS=$(o deps_id) AGENT=$(o agent_id)
IMAGE="$ECR:$(git rev-parse --short HEAD)"
# Kept between runs of this script: Postgres on the box was created with it. Gitignored.
PW=deploy/terraform/agentcore/.db_password
[ -s "$PW" ] || (umask 077; openssl rand -hex 16 > "$PW")
DB_PASSWORD=$(cat "$PW")
export IMAGE ISSUER DEPS_IP DB_PASSWORD SUBNETS ROLE_ARN SECURITY_GROUP
SUBNETS=$(o subnets) ROLE_ARN=$(o role_arn) SECURITY_GROUP=$(o security_group)

if ! aws ecr describe-images --repository-name "${ECR#*/}" --image-ids imageTag="${IMAGE##*:}" >/dev/null 2>&1; then
  aws ecr get-login-password | docker login --username AWS --password-stdin "${ECR%%/*}"
  docker build --platform linux/amd64 -t pap-api:dev .
  docker build --platform linux/amd64 -t "$IMAGE" deploy/agentcore
  docker push "$IMAGE"
fi

on() {  # run a command on a box through SSM and print its output
  local id=$1 cmd=$2 cid st params
  params=$(CMD="$cmd" python3 -c 'import json,os; print(json.dumps({"commands":["set -e",os.environ["CMD"]],"executionTimeout":["3000"]}))')
  cid=$(aws ssm send-command --instance-ids "$id" --document-name AWS-RunShellScript \
    --parameters "$params" --query Command.CommandId --output text)
  while :; do
    sleep 3
    st=$(aws ssm get-command-invocation --command-id "$cid" --instance-id "$id" --query Status --output text 2>/dev/null || echo Pending)
    case "$st" in Pending|InProgress|Delayed) ;; *) break ;; esac
  done
  aws ssm get-command-invocation --command-id "$cid" --instance-id "$id" --query StandardOutputContent --output text
  [ "$st" = Success ] || { aws ssm get-command-invocation --command-id "$cid" --instance-id "$id" --query StandardErrorContent --output text >&2; return 1; }
}

echo "== boxes"
aws s3 cp --quiet deploy/agentcore/box.sh "s3://$BUCKET/work/box.sh"
aws s3 cp --quiet scripts/bench_agentcore.py "s3://$BUCKET/work/bench_agentcore.py"
uv run --no-sync python -m scripts.agentcore env | aws s3 cp --quiet - "s3://$BUCKET/work/agent.env"
ENV="export IMAGE=$IMAGE ISSUER=$ISSUER DEPS_IP=$DEPS_IP DB_PASSWORD=$DB_PASSWORD AWS_DEFAULT_REGION=$AWS_REGION"
for id in "$DEPS" "$AGENT"; do
  for _ in $(seq 40); do
    [ "$(aws ssm describe-instance-information --filters "Key=InstanceIds,Values=$id" --query 'InstanceInformationList[0].PingStatus' --output text)" = Online ] && break; sleep 5
  done
  on "$id" "for i in \$(seq 60); do [ -f /opt/pap/ready ] && break; sleep 3; done
aws s3 sync --quiet s3://$BUCKET/work/ /opt/pap/ && chmod 700 /opt/pap/box.sh
aws ecr get-login-password --region $AWS_REGION | docker login --username AWS --password-stdin ${ECR%%/*} >/dev/null 2>&1
docker pull -q $IMAGE"
done
on "$DEPS" "$ENV; docker inspect pg >/dev/null 2>&1 || { /opt/pap/box.sh deps; sleep 3; /opt/pap/box.sh keys; /opt/pap/box.sh seed; }
aws s3 cp --content-type application/json --recursive /opt/pap/public/ s3://$BUCKET/"
curl -fsS "$ISSUER/.well-known/openid-configuration" >/dev/null || { echo "issuer document is not public: check the account-level S3 Block Public Access" >&2; exit 1; }
on "$AGENT" "$ENV; docker rm -f agent >/dev/null 2>&1 || true; /opt/pap/box.sh agent"

echo "== AgentCore runtime (several minutes: V2 starts the container once and snapshots it)"
URL=$(uv run --no-sync python -m scripts.agentcore create)
echo "$URL"

echo "== benchmark"
OUT=deploy/results/agentcore; mkdir -p "$OUT"
before=$(on "$AGENT" "$ENV; /opt/pap/box.sh cpu")
on "$DEPS" "$ENV; /opt/pap/box.sh bench --arm self=http://$(o agent_ip):8003/a2a/v1 --arm 'agentcore=$URL'" | tee "$OUT/bench.jsonl"
after=$(on "$AGENT" "$ENV; /opt/pap/box.sh cpu")
printf 'before %s\nafter %s\n' "$before" "$after" | tee "$OUT/self_cpu.txt"
echo "Results are in $OUT. In about 15 minutes: uv run python -m scripts.agentcore usage"
echo "Then: scripts/agentcore_destroy.sh"
