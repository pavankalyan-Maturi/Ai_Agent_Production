#!/usr/bin/env bash
# Remove everything of the AgentCore comparison. Safe to run again until it prints "Teardown complete".
set -uo pipefail
cd "$(dirname "$0")/.."
export AWS_PAGER="" AWS_REGION=us-east-1
export TF_VAR_alert_email="${TF_VAR_alert_email:-x@example.com}" TF_VAR_expires_on="${TF_VAR_expires_on:-unknown}"
rc=0
uv run --no-sync python -m scripts.agentcore delete || rc=1
# AgentCore releases its network interfaces a little after the runtime is gone, and the subnets
# cannot go before that.
for try in 1 2 3 4; do
  terraform -chdir=deploy/terraform/agentcore destroy -input=false -auto-approve && break
  [ "$try" = 4 ] && rc=1 || { echo "retrying in 2 minutes ($try/3)"; sleep 120; }
done
left=$(aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=pap \
  --query 'ResourceTagMappingList[].ResourceARN' --output text) || rc=1
# Terminated instances keep their tags for about an hour, so ask EC2 what still runs.
run=$(aws ec2 describe-instances --filters Name=tag:project,Values=pap Name=instance-state-name,Values=pending,running,stopping,stopped \
  --query 'Reservations[].Instances[].InstanceId' --output text) || rc=1
[ -z "$left" ] || printf 'still tagged (terminated instances may stay listed for an hour):\n%s\n' "$left"
[ $rc -eq 0 ] && [ -z "$run" ] || { echo "TEARDOWN INCOMPLETE: run this script again" >&2; exit 1; }
rm -f deploy/terraform/agentcore/.db_password
echo "Teardown complete. Check the Billing console tomorrow."
