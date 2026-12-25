# ADR 017: Compare our agent service with Bedrock AgentCore Runtime (Phase 10)

Status: proposed. Date: 2026-12-25. The code is ready. Nothing has run on AWS, so every AgentCore
number here is NOT MEASURED. Prices are us-east-1 list prices.

## Question
Should this agent run on AgentCore Runtime or on our own service (ADR 016)? Compare cost, latency and
control with the same container, the same settings and the same dependencies.

## Decision
1. **Same service, no rewrite.** AgentCore can be told the A2A port and path, so the container keeps
   8003 and `/a2a/v1`. The service gains only `GET /ping`. We do not adopt AgentCore's SDK, Memory
   or Gateway: that would compare two products, not two places to run one.
2. **Fake model, 200 ms per call.** The code is the same in both arms, so answers do not differ. What
   differs is the time and money around the model. It also means no model key on AWS and no question
   about whether credits pay for Claude.
3. **Two equal boxes.** Postgres, PgBouncer, Redis, the model and the load client are on one m7i.large.
   Our agent is alone on another (2 vCPU, 8 GB, the size of an AgentCore session).
4. **Tokens are checked twice.** AgentCore checks issuer, audience and scope. The service checks them
   again, because the tenant must come from a token it verified itself. The issuer's public
   documents are in S3, because AgentCore must reach them over public HTTPS.
5. **No internet route for the agent.** Private subnets with endpoints for ECR, logs and S3.
6. **boto3 makes the runtime, Terraform the rest.** The pinned provider 6.20.0 cannot set the platform
   version, architecture, port or path.
7. **x86, not ARM.** It is the image CI builds and scans. ARM is about 15% cheaper on AgentCore.

## What AgentCore changes for this code
Platform V2 starts the container once, waits for `/ping`, and freezes the process. Every session is a
copy of that snapshot. Three things in our service would have gone wrong:

| Assumption | On AgentCore | Fix (both arms) |
|---|---|---|
| Startup leaves pooled Postgres connections open | A restored socket is dead | Setup uses its own connection; pools start empty. A test counts open sockets |
| OpenTelemetry takes trace ids from `random` | Every session gets the same ids | Ids come from the kernel |
| One hourly purge loop per process | One loop per session | `PAP_AGENT_TASK_RETENTION_DAYS=0` turns it off; another process must purge |

`/ping` answers `HealthyBusy` while a run is open, or an idle session with a background run is stopped.

## Control: what we would give up (from the docs and our code)
| Topic | Our service | AgentCore |
|---|---|---|
| Isolation | Tenants share a process; the token separates them | One microVM per session, bound to the token's `sub` |
| Limits per process (16 runs, judge's daily cap) | Work as written | Count per session, so they cap nothing. Must move to Redis |
| Metrics | Prometheus scrapes `/metrics` | No scrape. Metrics must be pushed (OTLP or CloudWatch) |
| Audit log (SQLite) | Per pod | Lost with the session. Must move to Postgres |
| Signed agent card | Card and key set served | Only the card path is documented, so the key set needs another host |
| Postgres connections | Grow with replicas | Grow with sessions. PgBouncer is required |
| Scaling, patching, cold starts | Ours | AWS's |

## Cost model (ESTIMATE)
AgentCore bills CPU only while it is used, and memory until the session ends. One run uses about
0.05 vCPU-seconds (measured locally, RESULTS), which is $0.002 per 1,000 runs. Memory costs more: 0.35 GB
(a guess with the embedding model) held for one idle minute is $0.12 per 1,000 sessions. **The idle
timeout, not the work, sets the price**, so it is 60 s here and not the default 15 minutes.
An always-on m7i.large is about $74 a month, the price of roughly 600,000 one-question sessions. Model
tokens cost far more than either.

## Alternatives
- *Public network mode*: simpler, but Postgres and Redis would need public addresses.
- *Cognito or a public Keycloak as issuer*: a second identity provider, or a server to expose, for a
  benchmark that needs one public key.
- *EKS for our arm*: closest to Phase 8, but $0.10/h more and it adds nothing to the latency question.
- *Claude on Bedrock*: worth its own test if model hosting becomes the question.

## Revisit when
- The run is done: fill RESULTS "Phase 10" and choose. My expectation is that AgentCore fits spiky, low
  or untrusted-code traffic and our service fits steady traffic. UNVERIFIED until then.
- A provider upgrade can describe the runtime in Terraform.

## Sources (read 2026-12-25)
[Pricing](https://aws.amazon.com/bedrock/agentcore/pricing/),
[A2A contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-a2a-protocol-contract.html),
[V2 snapshots](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-v2-optimize.html),
[sessions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-sessions.html),
[VPC](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-vpc.html).
