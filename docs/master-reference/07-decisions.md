# Decisions and versions

Every significant choice in the platform has an ADR in `docs/adr/`, and every version is pinned in `docs/SPEC.md`, where a pin change needs an ADR. This tab condenses all 14 ADRs into what was chosen, what was rejected and why, and what evidence would make you switch. Then it lists every pin, the pin changes, and what was cut or challenged.

## How to answer "why X and not Y"

Use four beats, and the interviewer will hear an architect rather than a fan of a tool:

1. **The constraint** that mattered most (tenant isolation, one person, about $100 of credit, no GPU in the sandbox, a one-day cloud window).
2. **The options** you actually considered, named.
3. **The evidence**: a measurement from this project where one exists, otherwise the specific mechanism.
4. **The reversal condition**: what you would need to see to switch. This is the part most candidates skip.

Example: "pgvector, not Qdrant. The constraint was tenant isolation in one place. Qdrant is one more stateful service to secure and back up. The risk with pgvector is filtered recall, so I measured it: a small tenant on a shared HNSW index got 0.015 recall@10 with iterative scan off and 0.845 with it on. I'd move to a dedicated vector store at tens of millions of vectors per tenant, or if p95 under filtered search stopped meeting the SLO."

## The 14 decisions at a glance

| ADR | Decision | Main alternative rejected | Why | What would flip it |
|---|---|---|---|---|
| 001 | FastAPI app factory, split probes, PgBouncer transaction mode from day one, OTel to Langfuse, compose profiles | Module-level `app`; OTel metrics via the collector | No import-time side effects, so tests stay order-independent; one fewer hop for one service | More services, at which point OTel metrics pay off |
| 002 | One Postgres table with pgvector HNSW + FTS, RRF k=60, optional rerank, contextual retrieval off | A separate vector DB; BM25 extension now; rerank on by default | Isolation in SQL; iterative scan fixed filtered recall; rerank's 20-30x CPU latency not earned | Scale beyond one Postgres; FTS shown to be the bottleneck |
| 003 | S3 to RabbitMQ quorum queues to Celery, DLQ, Postgres job ledger, idempotency key | Redis broker; Kafka or SQS; requeue on unknown errors | Per-message dead-lettering and delivery limits; unknown errors to DLQ so a bug cannot hot-loop | AWS-native deploy (SQS with a redrive policy) |
| 004 | Hand-built LangGraph `StateGraph` (start, plan, act, approve, degrade), AsyncPostgresSaver, budgets in the graph, HITL interrupt before `act` | `create_react_agent`; budget in the model client; interrupt inside `act`; MemorySaver | Budgets and approval need explicit routing; interrupting inside `act` re-runs calls on resume | A framework that exposes routing hooks for budgets |
| 005 | Compaction on; experience memory off with an admission gate; reflection only on external signals | Rewriting state for compaction; LLM judge for memory outcomes; reflection on every answer | Keep the audit trail; outcomes must be external; reflection without signal flips correct answers | An eval that shows memory gains on your workload |
| 006 | Your `mcp-rbac-gateway` as the zero-trust layer, `sentinel.yaml` default deny, called step by step | `@guard` on each tool; the library's in-memory broker as the only approval path | Audit rows need tenant, request and trace ids; approvals must survive restart | The library adding a context parameter to `guard()` |
| 007 | Stateless MCP server (spec 2026-07-28), OAuth resource server only, behind the gateway's HTTP proxy | Stateful Streamable HTTP with a session store; tenant in a header or argument | Stateless means any replica serves any request; tenant only from the token | Long-lived server-initiated streams that need a session |
| 008 | A2A 1.0 card signed with JWS ES256, JWKS served, ES256-only verifier with a trusted `jku`; RAG-MCP tool retrieval off by default | Unsigned card; a top-level `a2a/` package | Blocks algorithm confusion and key substitution; avoids shadowing the SDK | More than about 50 tools per role, where retrieval pays off |
| 009 | Keycloak OIDC, regex PII at the graph edges, delimiting spotlight | Presidio or an NER model; an LLM injection classifier; Cognito; keeping the admin key | Same rule set as the gateway; the classifier is injectable; Cognito is AWS-only | Names in answers mattering to a tenant (Presidio) |
| 010 | CaMeL-lite plan/data separation with a taint ledger, plus step + trace tool policy | Full CaMeL interpreter; an LLM judge per tool call; blocking all tainted data in sinks | Same separation for this tool set without an interpreter; rules cost 0.01 ms and are not injectable | Tools whose inputs need free-text from untrusted data |
| 011 | LiteLLM 1.110.0 for routing only; rate limits and the tenant-scoped cache in the API | LiteLLM's own cache and virtual keys; upstream image; RedisVL; Envoy AI Gateway or Kong | LiteLLM's cache key has no tenant; upstream image is root; numpy scan is 1.6 ms at 256 entries | Many teams needing per-key budgets from one proxy |
| 012 | One eval gate: paired bootstrap per question on the shipped config, judge gated by kappa ≥ 0.6, cost cap | Fixed tolerance on a mean; unpaired tests; RAGAS or DeepEval; a bigger judge | Pairing cancels question difficulty; the judge must beat the lexical rule | Haiku's kappa falling below 0.6 |
| 013 | vLLM 0.34.0 on one L40S, Llama-3.1-8B + EAGLE-3 head, behind LiteLLM with fallback to Haiku | SGLang; TGI or TensorRT-LLM; Ollama; Qwen3-8B | SPEC pin and LiteLLM's best-trodden self-hosted path; TRT needs per-GPU engine builds | A workload where SGLang's RadixAttention measurably wins |
| 014 | Raw Terraform, local state, public subnets with no NAT, EKS 1.34, Helm add-ons, Argo CD for the app, Crunchy PGO, KEDA on CPU | `terraform-aws-modules/eks`; S3 + DynamoDB state; NAT; app-of-apps; RDS or CloudNativePG | Readable and auditable for one cluster that lives hours; PGO's native engine is pgBackRest | A long-lived environment (modules, remote state, private subnets) |

## ADR 001: runtime and observability stack (Phase 0)

- **App factory** (`uvicorn --factory apps.api.main:create_app`): tests build an app with an in-memory span exporter and fake readiness checks.
- **Probes split by purpose.** `/healthz` touches nothing, so a Postgres blip never restarts healthy pods. `/readyz` checks Postgres through PgBouncer and Redis concurrently under a timeout, returns 503 with per-check status, and reports only the exception type, because messages can carry DSNs.
- **PgBouncer in transaction mode from day one** with `prepare_threshold=None`, because that is the setting that breaks LangGraph's checkpointer later if forgotten.
- **Metrics labelled by route template**, not raw path, so a scanner hitting random URLs cannot blow up cardinality (tested).
- **Traces: OTel SDK to the Collector to Langfuse v4.** The collector deletes `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions` and auth headers as defence in depth; the app also defaults `otel_capture_content=false`.
- **Compose profiles** `core`, `obs`, `llmobs`, `full` (later `auth`), because Langfuse v4 needs ClickHouse, its own `noeviction` Redis and S3.

## ADR 002: retrieval (Phase 1A)

- One `chunks` table, primary key `(tenant_id, chunk_id)`, HNSW cosine (m=16, ef_construction=64), a generated `tsvector` with GIN. Chunk ids are sha256 of tenant, doc, ordinal and text, so re-ingest is an idempotent upsert.
- Iterative scan `relaxed_order` with `ef_search` and `max_scan_tuples` set per transaction, results re-sorted afterwards.
- FTS with `ts_rank_cd`, labelled "not BM25" everywhere.
- RRF k = 60 over 50 candidates from each side.

| Option | Why not (now) | When to switch |
|---|---|---|
| Qdrant, Weaviate or another vector DB | One more stateful service; isolation would live in two places | Tens of millions of vectors per tenant, or filtered p95 misses the SLO |
| BM25 extension (pg_search, VectorChord-bm25) | Needs a non-stock Postgres image | FTS shown to be the bottleneck on a keyword-heavy set |
| Rerank on by default | Gain inside the CI, about 1.3 s p50 on CPU | A GPU, or a measured gain on your data |

## ADR 003: ingestion (Phase 1B)

- `POST /v1/ingest` writes a ledger row keyed by `sha256(tenant, bucket, key, etag)` and publishes to a RabbitMQ quorum queue.
- Celery with `acks_late`, `prefetch=1`, `task_reject_on_worker_lost` and `task_acks_on_failure_or_timeout=False`.
- Transient errors retry with full-jitter backoff. Poison input (missing object, too big, not UTF-8, empty) and unknown exceptions are rejected without requeue, so they land in the DLQ.

| Option | Why not | When to switch |
|---|---|---|
| Redis as broker | No per-message dead-lettering or delivery limits; Redis already serves the cache | Never for this workload |
| Celery result backend | Duplicates the ledger; Postgres is the source of truth | |
| Kafka | More infra than the load needs | Event streaming to many consumers |
| SQS | Same DLQ semantics via a redrive policy | The AWS runbook path |

## ADR 004: agent graph (Phase 2)

```
START -> start -> plan --(final answer)--------------------> END
                  plan --(tool calls, none flagged)--> act --> plan
                  plan --(a flagged tool)--> approve --> act --> plan
                  plan --(budget exhausted)--> degrade --> END
```

- `ChatModel.decide(messages, tools) -> Decision` is the seam: `ScriptedModel` in CI ($0, deterministic), `AnthropicModel`, and later `GatewayModel` over LiteLLM.
- Tools are `fn(tenant_id, args)`; `tenant_id` comes from graph state, set from the authenticated request. A model that puts `tenant_id` in its arguments changes nothing (tested).
- `thread_id = "{tenant}:{run_id}"`; `setup()` runs behind an advisory lock; `durability="sync"` on every invoke (amended in Phase 2B).

| Option | Why not |
|---|---|
| `create_react_agent` | Hides the routing needed for budgets and approval (pinned but unused) |
| Budget inside the model client | The graph would not know why it stopped, so it could not degrade gracefully |
| Interrupt inside `act` | On resume the node re-runs from the top and repeats calls that already ran |
| `MemorySaver` in production | Loses runs on restart |

## ADR 005: compaction, memory, reflection (Phase 2B)

- Compaction changes only the view sent to the model; the transcript stays append-only, so the checkpoint reducer stays `operator.add` and audit sees everything.
- Memory off by default, with the gate (length, answer leak, secrets, duplicates, then a transfer replay). The gate on the memory arms became report-only once memory was shown to hurt, and the gate now protects the shipped config.
- Reflection only on `citations_grounded` and `last_tools_failed`.

| Option | Why not |
|---|---|
| Rewriting state messages to compact | Needs a custom reducer and loses the audit trail |
| An LLM judge labelling memory outcomes | Not external: the grader, user feedback or tests are |
| Admitting on a success label alone | A success can be lucky; the replay catches items that do not transfer |
| Reflection on every answer | Doubles cost with no signal behind it |
| `continue-on-error` on the failing memory job | Would also hide a regression of the default path |

## ADR 006: tool governance with mcp-rbac-gateway (Phase 3A)

- Pin `mcp-rbac-gateway>=0.2.0,<0.3`, read from the published wheel before integrating.
- `sentinel.yaml`: `default_action: deny`; `anonymous` denies everything; `researcher` gets `search`, `fetch_doc`, `calculator` with argument rules; `operator` inherits and adds `create_ticket`, which always requires approval. Scanner redacts secrets and PII and blocks injection at a score of 0.7 or more.
- Role, like tenant, comes from the caller and never from the model. The model is offered only the tools its role can see.
- Each call runs `check_call`, the tool, `check_result`, then `record`, so the audit row carries `session_id = "tenant:<id>"`, `request_id` and `traceparent`.
- A denial becomes an observation (`error: tool_denied {...}`), not a crash.

## ADR 007: MCP server (Phase 3B)

- `mcp[cli]==2.3.*`: the pin moved from `2.0.*` for five CVEs in 2.0.1, with `validate_token_resource=True`.
- `streamable_http_app(stateless_http=True, json_response=True)` with a Host allowlist. No session ids, no per-process state.
- OAuth 2.1 resource server only. The verifier requires `exp`, `iss`, `sub`, `aud` equal to this server's resource URL (RFC 8707), a valid `tenant_id` and the `pap:search` scope. RFC 9728 metadata and `WWW-Authenticate` on 401.
- The gateway's `StatelessHttpProxy` sits in front, forwards `Authorization` and `_meta` unchanged, and audits with `transport=http-stateless`.

## ADR 008: A2A and tool retrieval (Phase 3C)

- `a2a-sdk[http-server,signing]>=1.1,<2` (1.3.1), spec 1.0, JSON-RPC at `/a2a/v1`, one skill `grounded-qa`, Bearer JWT with scope `pap:agent`.
- Card signed with JWS ES256 over the RFC 8785 canonical form; header has `kid`, `alg`, `jku`, `typ=JOSE`; JWKS at `/.well-known/jwks.json` with no private component.
- The verifier accepts only ES256 and only keys from a trusted `jku`. Tests cover tampering, a missing signature, a forged key under the same `kid`, and an untrusted `jku`.
- Tool retrieval runs after the governance filter, so it can only narrow, never widen.

## ADR 009: guardrails and auth (Phase 5A)

| Option | Why not | When to switch |
|---|---|---|
| Presidio or an NER model for PII | spaCy model in the image, about 10-50 ms per call, and a second rule set | Names and addresses in answers matter to a tenant |
| An LLM injection classifier (Prompt Guard, Llama Guard) | A model call per document, and injectable itself | If plan/data separation numbers had disappointed (they did not) |
| Datamarking or base64 spotlighting | Stronger in the paper but hurt citation reading | |
| Cognito | AWS-only, so compose and kind would need a second IdP | An AWS-only deployment |
| Admin key alongside JWT | Two auth paths to audit | Removed |

Open items recorded honestly: the approvals API takes the approver name from the request body, and pending approvals are not tenant-filtered (the library's broker is global, pinned `<0.3`).

## ADR 010: plan/data separation and tool policy (Phase 5B)

Limits written into the ADR: the `text` type lets an obedient reader poison a text answer; a wrong but valid value (a wrong date) is outside what any of this detects, and full CaMeL has the same limit; taint is token-level, so a paraphrase is not tainted; the policy is code, not yet in `sentinel.yaml`.

## ADR 011: LLM gateway (Phase 4)

- LiteLLM proxy owns model aliases (`agent-default`, `agent-fast`, `mock*`), retries and fallbacks. Own image on `python:3.12-slim`, uid 10001, read-only rootfs, `cap_drop: ALL`, no DB, no published port; `allowed_routes` limits it to chat completions, models and health.
- Rate limits are Redis token buckets in one Lua script using Redis `TIME`, keyed `rl:{tenant}:{sub}:{rpm|tpm}`; TPM is estimated before the call; 429 carries `Retry-After`.
- Exact cache under `llm:exact:{tenant}:`; semantic only for single-turn, temperature-0, tool-less prompts with the salient guard. Only completed streams are written.
- Version check on 2026-11-27: 1.110.0 had 0 known advisories; pinned over the 2-day-old 1.111.0 as a one-week cooldown; 1.107.0 is banned.

## ADR 012: eval gate (Phase 6)

- One workflow on PRs touching `agent/`, `evals/` or `retrieval/`, and on main pushes (which seed the shared response cache). One Haiku run per PR instead of three arms.
- A "higher is better" metric fails when the 95% CI upper bound of (PR − base) is below 0 and the mean drop is at least `min_effect`.
- Cost cap: new spend of agent run plus judge at most $0.30 per run.
- Tradeoff: a real prompt change re-samples every call, so drops smaller than about 0.03 to 0.05 F1 at n=100 can be missed.

## ADR 013: vLLM serving (Phase 7)

| Option | Why not |
|---|---|
| SGLang | Comparable throughput and RadixAttention prefix reuse; kept the SPEC pin and LiteLLM's best-trodden self-hosted path |
| TGI | Maintenance mode |
| TensorRT-LLM | Per-GPU engine builds, too heavy for a one-hour rental |
| Ollama or llama.cpp | No continuous batching at the level being measured |
| Qwen3-8B | Good model, but its EAGLE-3 heads are community-built and less tested |

Recorded risk: vLLM's prefix cache is cross-tenant at the KV level. It leaks nothing through outputs, but timing side channels on shared prefixes are a known risk; acceptable on a single-tenant GPU box, to be revisited before multi-tenant serving. Fallback to Haiku can surprise the bill during a GPU outage.

## ADR 014: AWS burst (Phase 8)

| Choice | Alternative | Why this one for a one-day burst | Production answer |
|---|---|---|---|
| Raw Terraform resources | `terraform-aws-modules/eks` | About 150 more lines, but no 10 sub-modules to audit | Modules, pinned |
| Local state | S3 + DynamoDB backend | A second stack to bootstrap and destroy; leftovers found by the `project=pap` tag | Remote state |
| Public subnets, no NAT | Private nodes + NAT | Saves about $1.10 a day; EKS endpoint and ALB admit only `allowed_cidr` | Private subnets with NAT or VPC endpoints |
| Helm CLI for add-ons, Argo CD for the app | App-of-apps | CRD ordering problems for one day | App-of-apps |
| Crunchy PGO | CloudNativePG; RDS | pgBackRest is PGO's native engine (CNPG uses Barman); RDS makes the drill a console click | Depends on the team; RDS is often right |
| Secrets Manager container, value copied by the up script | External Secrets Operator | One more controller and CRD set | ESO |
| KEDA on a CPU trigger | Plain HPA | Honest note in the ADR: on CPU alone KEDA is an HPA wrapper; it earns its place with RabbitMQ queue depth and scale-to-zero | KEDA on queue depth |

Cost guards enforced in code and tested: no NAT; `allowed_cidr` cannot be `0.0.0.0/0`; 1 to 4 nodes; standard support only; an AWS Budget emailing at 50% and 100%; `force_destroy` on S3 and ECR and 0-day secret recovery so destroy completes; `BURST_CONFIRM=yes` required; the destroy script removes ALB and EBS through Kubernetes first, then lists leftovers and fails loudly.

## Every pinned version

| Component | Pin | Source |
|---|---|---|
| Python | 3.12 | SPEC |
| FastAPI, Uvicorn, Pydantic, pydantic-settings | 0.165.x, 0.54.x, 2.13.x, 2.16.x | SPEC |
| OpenTelemetry SDK + OTLP HTTP exporter | 1.45.x; instrumentation-fastapi 0.66b2 | SPEC |
| OTel GenAI semconv | schema 1.44.0 via opentelemetry-semantic-conventions 0.66b2 (Development status) | ADR 005 |
| Postgres + pgvector | Postgres 17 + pgvector 0.8.6 (`pgvector/pgvector:0.8.6-pg17`) | SPEC |
| PgBouncer | 1.24.1, transaction pooling, no prepared statements | SPEC |
| Redis | 7.4 | SPEC |
| OTel Collector contrib, Prometheus, Grafana, Loki | 0.140.0, 3.7.3, 12.2.1, 3.5.7 | SPEC |
| Langfuse | v4 (image tag `4`, observed 4.88.0) + ClickHouse 25.12 | SPEC |
| S3-compatible store | SeaweedFS 4.01 | ADR 001 |
| LangGraph | langgraph 1.2.24, checkpoint 4.3.2, checkpoint-postgres 3.2.1, prebuilt 1.1.3; psycopg 3 | ADR 004 |
| MCP | spec 2026-07-28; `mcp[cli]==2.3.*` (2.3.0) | ADR 007 |
| A2A | spec 1.0; `a2a-sdk>=1.1,<2` (1.3.1) | ADR 008 |
| Tool governance | `mcp-rbac-gateway>=0.2.0,<0.3` | ADR 006 |
| LiteLLM proxy | `litellm[proxy]==1.110.0`, own image, uid 10001; never 1.107.0 | ADR 011 |
| Load test | `locust==2.47.0` via `uvx` | SPEC |
| RabbitMQ, Celery, kombu | `rabbitmq:4.2-management-alpine` (quorum queues), Celery 5.7.x, kombu 5.7.x | ADR 003 |
| S3 client | boto3 1.44.x; moto 5.2.x in tests | SPEC |
| Keycloak | `quay.io/keycloak/keycloak:26.4.2`, compose profile `auth`, dev mode | ADR 009 |
| Embedder, reranker | `BAAI/bge-small-en-v1.5` (384-d), `Xenova/ms-marco-MiniLM-L-6-v2`, both fastembed on CPU | ADR 002 |
| Models | `claude-sonnet-5-5` default generation, `claude-haiku-5-5` for bulk work and the judge | SPEC |
| vLLM | 0.34.0 (`vllm/vllm-openai:v0.34.0`), Llama-3.1-8B-Instruct, draft `yuhuili/EAGLE3-LLaMA3.1-Instruct-8B` | ADR 013 |
| Burst IaC | Terraform 1.13.4, hashicorp/aws 6.20.0, EKS 1.34 standard support, k3s v1.34.1+k3s1 | ADR 014 |
| Burst add-ons | LBC chart 3.2.0, metrics-server 3.13.0, KEDA 2.18.1, Argo CD chart 9.1.0, Chaos Mesh 2.7.3, Crunchy PGO 5.8.2 (pin UNVERIFIED: OCI registry not reachable from the sandbox) | ADR 014 |

## Pin changes and deviations from the SPEC (each recorded)

| Change | Reason | Where |
|---|---|---|
| `mcp` 2.0.* to 2.3.* | pip-audit flagged five CVEs in 2.0.1 | ADR 007 |
| `a2a/` package renamed `agent_a2a/` | A top-level `a2a/` shadows the SDK's import | ADR 008 |
| LiteLLM 1.110.0, not the newest | One-week cooldown on a package with a supply-chain incident in its history | ADR 011 |
| LangGraph durability `async` to `sync` | 8 of 30 kills lost a checkpoint | ADR 004 amendment |
| SeaweedFS instead of MinIO | MinIO images unpullable | ADR 001 |
| Layout: memory in `agent/memory.py` (no top-level `memory/`), workers in `apps/ingest/` (not `apps/worker/`), A2A in `agent_a2a/` | Only the A2A rename has a recorded reason | SPEC's layout was a sketch; the code is the truth |
| SPEC feature flags are constructor arguments | No env parser reads the SPEC names; switches are wired at construction | Research lab tab |

## What was cut, never built, or challenged

| Item | Status | Reason |
|---|---|---|
| Late chunking, HippoRAG graph retrieval, ColPali | Never built (cut list item 1); flags exist only as names in SPEC | Lowest value per dollar |
| GEPA vs MIPROv2 prompt optimisation | Cut by your decision on 2026-11-27 (cut list item 2) | Credit better spent on the eval gate, which is never cut |
| A2A signing | Was cut list item 3, but built and tested | |
| Disaggregated prefill/decode, KV offload | Not built (cut list item 4) | Needs more than one GPU |
| EKS | Kept: the run cost $0.64 (cut list item 5 offered kind or k3s instead) | |
| KEDA | Kept but challenged in ADR 014 | On CPU alone it is an HPA wrapper |
| An LLM judge per tool call | Rejected | Injectable, and a model call per step |
| A dedicated vector DB | Rejected | pgvector with iterative scan met the need |
| RAGAS or DeepEval | Rejected | Extra prompts that would still need calibrating |

**Never cut, by rule:** tests, the CI eval gate, RESULTS.md honesty, guardrail evals.

**Non-goals in SPEC:** chaos engineering beyond one Chaos Mesh experiment, RL training, multi-tenant SaaS billing.
