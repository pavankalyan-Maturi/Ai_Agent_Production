# Runbook: AgentCore comparison (human-run)

Status: rehearsed locally with the real container, minus AWS. Nothing here has run on AWS.
Design: ADR 017. Region: us-east-1.

## Cost (ESTIMATE, list prices; check them on the day)
| Item | Price |
|---|---|
| 2x m7i.large | $0.20/h |
| 3 interface endpoints | $0.03/h |
| 2 public IPv4 addresses, 60 GB disk | $0.02/h |
| AgentCore Runtime, about 60 sessions | under $0.15 in total |
| ECR, S3, logs | under $0.05 in total |
| **A 3-hour session** | **about $1** |

No paid model is called. The boxes power off after 5 hours. If you forget the rest, the endpoints
cost about $0.72 a day. A $5 budget sends an email at 50% and 100%, but billing data lags by hours.

## Before
- [ ] In Billing > Credits, check the balance, the expiry date and the covered services.
- [ ] Create a new access key for the `pap-burst` IAM user (the old one is inactive). It must be able to
      manage EC2, VPC, IAM roles, ECR, S3, SSM, CloudWatch, Budgets and Bedrock AgentCore.
- [ ] Tools as in `aws-burst.md` step 0 (aws CLI v2, terraform 1.13.x, docker, uv). No kubectl or helm.
- [ ] S3 Block Public Access is off at account level, or the issuer document cannot be read.

## Run
```bash
aws configure                       # the new key, region us-east-1
uv sync --frozen
export BURST_CONFIRM=yes TF_VAR_alert_email=you@example.com TF_VAR_expires_on=$(date -u +%F)
scripts/agentcore_up.sh 2>&1 | tee ~/agentcore.log
```
It makes the stack, builds the image, starts both arms and prints one JSON line per case. It is safe to
run again after a failure. "added" is latency without the 400 ms of model time.

About 15 minutes later, read what AgentCore billed (run it again until the numbers stop moving):
```bash
uv run python -m scripts.agentcore usage | tee deploy/results/agentcore/usage.txt
```

## Tear down, the same day
```bash
scripts/agentcore_destroy.sh        # run again until it prints "Teardown complete"
```
Then deactivate the access key, and check the Billing console the next day.

## If something fails
- `issuer document is not public`: see the last item under "Before".
- `runtime is CREATE_FAILED`: the reason is printed. Logs: CloudWatch, `/aws/bedrock-agentcore/runtimes/`.
- `FAIL: agentcore does not answer`, `http 401` or `403`: compare the token's audience and scope with
  `runtime_request` in `scripts/agentcore.py`.
- `rpc ... version`: the `A2A-Version` header did not reach the container (UNVERIFIED that it does).
- Subnets that will not delete: AgentCore has not released its network interfaces yet. Wait, run again.

## Send back
`deploy/results/agentcore/` (three files) and any error text. They hold no secrets.
