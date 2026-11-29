# Architecture

## System at a glance

The platform has four entry points (chat stream, agent tasks over A2A, MCP tools, ingestion) that share one tenant model: the tenant always comes from a verified token, and every query, cache key, checkpoint thread and audit row carries it.

```mermaid
flowchart LR
  subgraph Clients
    U[App or user]
    EA[External agent]
    MC[MCP client]
  end
  subgraph Edge["Edge: apps/api (FastAPI)"]
    AUTH[OIDC verifier<br/>apps/api/auth.py]
    RL[Token buckets<br/>gateway/ratelimit.py]
    CACHE[Exact + semantic cache<br/>gateway/cache.py]
    SSE["/v1/chat/stream SSE<br/>apps/api/chat.py"]
    ING["/v1/ingest<br/>apps/api/ingest.py"]
    SEC["/api/v1/security/*<br/>audit + approvals"]
  end
  subgraph AgentSvc["Agent: agent_a2a + agent"]
    CARD[Signed agent card<br/>agent_a2a/card.py]
    RPC["/a2a/v1 JSON-RPC<br/>agent_a2a/server.py"]
    G[LangGraph graph<br/>agent/graph.py]
    GOV[mcp-rbac-gateway<br/>agent/governance.py + sentinel.yaml]
    GR[Guardrails<br/>guardrails/*]
  end
  subgraph MCPSvc["MCP: mcp_server"]
    MGW[StatelessHttpProxy<br/>mcp_server/gateway.py]
    MS[MCPServer pap-retrieval<br/>mcp_server/server.py]
  end
  subgraph LLM["LLM plane"]
    LIT[LiteLLM 1.110.0<br/>gateway/litellm.yaml]
    CL[Claude Sonnet / Haiku 5.5]
    VL[vLLM 0.34 on GPU<br/>serving/]
    MOCK[Mock LLM<br/>gateway/mock_llm.py]
  end
  subgraph Data["Data plane"]
    PGB[PgBouncer 1.24.1]
    PG[(Postgres 17 + pgvector 0.8.6<br/>chunks, ingest_jobs, checkpoints,<br/>agent_memory, agent_tickets)]
    R[(Redis 7.4<br/>buckets + cache)]
    S3[(S3: SeaweedFS / AWS S3)]
    MQ[[RabbitMQ 4.2<br/>ingest + ingest.dlq]]
    W[Celery workers<br/>apps/ingest/tasks.py]
  end
  subgraph Obs["Observability"]
    OT[OTel Collector]
    LF[Langfuse v4]
    PR[Prometheus + Grafana + Loki]
  end
  U --> AUTH --> RL --> CACHE --> SSE --> LIT
  U --> ING --> MQ --> W --> S3
  W --> PGB --> PG
  EA --> CARD
  EA --> RPC --> G
  G --> GR
  G --> GOV --> PG
  G --> LIT
  MC --> MGW --> MS --> PG
  LIT --> CL
  LIT --> VL
  LIT --> MOCK
  RL --> R
  CACHE --> R
  G -. spans .-> OT
  SSE -. spans .-> OT
  OT --> LF
  OT --> PR
```

**What each layer owns, in one line each:**
- **Edge** authenticates (Keycloak OIDC, `pap:chat`, `pap:ingest`, `pap:admin` scopes), rate-limits per `(tenant, sub)`, serves cached answers and streams SSE.
- **LLM plane**: LiteLLM owns model aliases, retries and fallbacks only. Caching and limits live in the API because LiteLLM's cache keys have no tenant id (ADR 011).
- **Agent**: a LangGraph planner/executor with a Postgres checkpointer, budgets, human approval, compaction and grounded reflection. Every tool call goes through mcp-rbac-gateway; guardrails sit at the edges of the graph and between plan and act.
- **MCP**: a stateless MCP 2026-07-28 server exposing `search` and `fetch_doc`, reachable only through the library's `StatelessHttpProxy`.
- **Data plane**: one Postgres for vectors, FTS, job ledger, checkpoints, memory and tickets; Redis for buckets and cache; RabbitMQ only for ingestion.

## Path 1: a chat stream request

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant A as API /v1/chat/stream
  participant K as OIDC verifier (JWKS cached)
  participant R as Redis
  participant L as LiteLLM proxy
  participant M as Model (Claude / vLLM / mock)
  C->>A: POST messages, Bearer JWT
  A->>K: verify iss, aud, exp, sub, tenant_id, scope pap:chat
  K-->>A: Principal(sub, tenant, scopes)
  A->>R: EVALSHA token bucket rl:{tenant}:{sub}:rpm and :tpm
  alt over limit
    A-->>C: 429 + Retry-After
  end
  A->>R: GET llm:exact:{tenant}:{sha256(model, messages, params)}
  alt exact or semantic hit
    A-->>C: event meta(cache=exact|semantic), delta, done
  else miss
    A-->>C: event meta(cache=miss)
    A->>L: stream chat completion (alias agent-default)
    L->>M: upstream call, 1 retry, fallback to agent-fast on 5xx
    loop tokens
      M-->>L: chunk
      L-->>A: chunk
      A-->>C: event delta
    end
    A->>R: SET completed stream only (exact + semantic namespace)
    A-->>C: event done
  end
  Note over C,A: Client disconnect raises CancelledError, the upstream httpx stream closes, LiteLLM closes its upstream (measured)
```

## Path 2: an agent task (A2A SendMessage)

```mermaid
sequenceDiagram
  autonumber
  participant X as External agent
  participant A2 as /a2a/v1 (agent_a2a/server.py)
  participant G as LangGraph run
  participant P as Policy + taint (guardrails)
  participant GV as Governance (mcp-rbac-gateway)
  participant T as Tools (search, fetch_doc, calculator)
  participant DB as Postgres
  X->>A2: GET /.well-known/agent-card.json (verify JWS ES256 against trusted jku)
  X->>A2: SendMessage, Bearer JWT (aud = A2A URL, scope pap:agent)
  A2->>G: ainvoke(tenant, role=researcher, question), durability="sync"
  G->>G: start: redact PII in question, add spotlight rule, recall memory if on
  loop until final, budget or policy stop
    G->>G: plan: budget check, compaction view, model.decide()
    G->>P: check_calls (taint_to_sink, sink_without_intent, sink_budget)
    G->>DB: checkpoint after each super-step
    alt flagged tool (create_ticket)
      G-->>A2: interrupt() = durable pause (fails closed for researcher)
    end
    G->>GV: check_call: RBAC, arg rules, input redaction, injection scan
    GV->>T: fn(tenant_id from state, redacted args)
    T->>DB: SELECT ... WHERE tenant_id = %s
    GV->>GV: check_result: output PII/secret redaction, injection score, audit row
    GV-->>G: observation (spotlighted) or tool_denied
  end
  G->>G: reflect: citations_grounded, last_tools_failed (max 1 retry)
  G->>G: redact PII in the answer
  G-->>A2: task completed with artifact "answer"
  A2-->>X: Task (owner tenant:sub)
```

## The agent state machine

```mermaid
stateDiagram-v2
  [*] --> start
  start --> plan
  plan --> act: tool calls, none flagged
  plan --> approve: a flagged tool (policy decides)
  plan --> degrade: budget exhausted (steps, tokens, USD)
  plan --> reflect: final answer and verifiers set
  plan --> [*]: final answer, no verifiers / policy stop
  approve --> act: approved or rejected (rejection answers every call)
  act --> plan
  reflect --> plan: external check failed and reflections left
  reflect --> [*]
  degrade --> [*]: marked partial answer, no extra model call
```

Rules that make this production-grade (ADR 004/005/010):
- `tenant_id` and `role` are set by the caller from the token and live in state; a model that puts `tenant_id` in tool arguments changes nothing (tested).
- `interrupt()` is the first statement of `approve`, because a node re-runs from the top on resume.
- A checkpoint is written after every super-step with `durability="sync"`; a tool step killed mid-way re-runs once on resume (at-least-once), so side-effecting tools are idempotent (`create_ticket` on tenant, title, body) or flagged.
- Policy verdicts are computed in `plan`, before the approval pause, so a refused call never reaches a human or the gateway. Two denials end the run with a fixed answer.

## Path 3: MCP tool calls from outside

```mermaid
flowchart LR
  C["MCP SDK v2 client<br/>mode auto: 2026-07-28"] -->|"Authorization: Bearer OAuth token<br/>X-Sentinel-Token: role"| GW["StatelessHttpProxy<br/>mcp-rbac-gateway 0.2.0"]
  GW -->|"role check, arg rules, header/body match -32020<br/>output redaction + injection block, audit with traceparent"| S["MCPServer pap-retrieval<br/>stateless_http=True, json_response=True"]
  S -->|"JwtVerifier: aud = resource URL, RFC 8707<br/>tenant_id claim, scope pap:search"| R["search / fetch_doc<br/>tenant from token only"]
  R --> PG[(Postgres)]
```

No session ids and no per-process state, so any replica serves any request; two replicas behind a round-robin transport passed in-process. The kind e2e is NOT RUN.

## Path 4: ingestion

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant S3 as S3
  participant A as API /v1/ingest (scope pap:ingest)
  participant J as ingest_jobs (Postgres)
  participant Q as RabbitMQ quorum queue "ingest"
  participant W as Celery worker (acks_late, prefetch 1)
  participant D as ingest.dlq
  participant P as chunks (Postgres)
  C->>S3: PUT object
  C->>A: POST bucket, key, etag (+ Idempotency-Key)
  A->>J: INSERT (tenant, sha256(tenant,bucket,key,etag)) ON CONFLICT DO NOTHING
  alt seen key
    A-->>C: 202 duplicate, nothing published
  else new
    A->>Q: publish task (delete ledger row if publish fails)
    A-->>C: 202 queued
  end
  Q->>W: deliver
  W->>J: claim (no-op if job already done)
  W->>S3: GET object (size cap, UTF-8 check)
  alt poison: missing, oversize, binary, empty, unknown bug
    W->>J: failed
    W->>D: Reject(requeue=False) via dead-letter exchange
  else transient: S3 timeout, DB OperationalError
    W->>Q: retry, full-jitter backoff (cap 60 s), max 5, then DLQ
  else ok
    W->>P: chunk, embed, upsert (chunk id = sha256 of tenant/doc/ord/text)
    W->>J: done
  end
  Note over Q,W: x-delivery-limit 5 dead-letters a message that keeps killing workers
```

## Tenancy and the data model

| Store | Key / scope | Where enforced |
|---|---|---|
| `chunks` | PK `(tenant_id, chunk_id)`; every query `WHERE tenant_id = %s`; HNSW cosine (m=16, ef_construction=64) + generated `tsvector` GIN | `retrieval/store.py` |
| `ingest_jobs` | PK `(tenant_id, idempotency_key)` | `apps/ingest/jobs.py` |
| LangGraph checkpoints | `thread_id = "{tenant}:{run_id}"` | `agent/runner.py` |
| `agent_memory` | per tenant, exact scan filtered by tenant | `agent/memory.py` (`PgMemoryBank`) |
| `agent_tickets` | tenant-scoped, idempotent on (tenant, title, body) | `agent/tools.py` |
| Governance audit | `session_id = "tenant:<id>"`, `request_id = tool_call_id`, W3C `traceparent` | `agent/governance.py` |
| Rate limits | `rl:{tenant}:{sub}:{rpm|tpm}` | `gateway/ratelimit.py` |
| LLM cache | `llm:exact:{tenant}:…`, `llm:sem:{tenant}:{sha(model, system, params)}` | `gateway/cache.py` |
| A2A tasks | owner `tenant:sub`; another tenant's `GetTask` returns not found | `agent_a2a/server.py` |
| MCP / A2A / API | tenant only from the verified JWT claim, never a header or argument | `apps/api/auth.py`, `mcp_server/auth.py` |

The one place tenants share anything is the vLLM prefix (KV) cache: it leaks nothing through outputs, but shared-prefix timing is a known side channel (ADR 013). Acceptable for a single-tenant GPU box; revisit before multi-tenant serving.

## Trust boundaries and defense in depth

```mermaid
flowchart TB
  subgraph Untrusted
    UQ[User question]
    DOC[Retrieved documents and tool outputs]
    EXT[External agents and MCP clients]
  end
  UQ --> L1[Layer 1: OIDC auth + scopes, tenant from token]
  L1 --> L2[Layer 2: PII redaction of the question in start]
  L2 --> PLAN[Planner model]
  DOC --> L3[Layer 3: Gateway output scan: secrets/PII redaction, injection score 0.7 or more blocks]
  L3 --> L4[Layer 4: Spotlighting: wrap in untrusted_data markers, strip forged markers]
  L4 --> L5[Layer 5: CaMeL-lite: store as $vN, planner sees a handle, quarantined typed extract]
  L5 --> PLAN
  PLAN --> L6[Layer 6: Step + trace policy on every proposed call: taint_to_sink, sink_without_intent, sink_budget, denial_limit]
  L6 --> L7[Layer 7: Gateway check_call: RBAC allowlist, argument regexes, input redaction, approval]
  L7 --> L8[Layer 8: HITL interrupt for side effects]
  L8 --> TOOLS[Tools: tenant from state]
  PLAN --> L9[Layer 9: PII redaction of the answer, raw blocks dropped from the checkpoint]
  EXT --> L1
```

Layer by layer, measured (Phase 5): the keyword scanner alone stops 25% of injected docs; Haiku ASR falls 30% → 20% (scanner) → 10% (spotlight) → 10% (policy) → 0% (camel). Only the structural layer (5) reaches zero, and it costs utility.

## Observability

```mermaid
flowchart LR
  API[API + agent + workers<br/>OTel SDK 1.45] -->|OTLP/HTTP| COL[OTel Collector 0.140<br/>strips gen_ai input/output messages,<br/>system instructions, auth headers]
  COL --> LF[Langfuse v4<br/>ClickHouse + own Redis noeviction + S3]
  API -->|/metrics, route-template labels| PROM[Prometheus 3.7.3]
  PROM --> GRAF[Grafana 12.2.1 dashboards]
  API -->|logs| LOKI[Loki 3.5.7]
  PROM --> AM[Alertmanager]
```

- Spans follow OTel GenAI semconv (schema 1.44.0 via `opentelemetry-semantic-conventions==0.66b2`): `chat {model}` and `execute_tool {name}` carry `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens/output_tokens`, `gen_ai.tool.name/call.id` and `pap.tenant_id`. No prompt, argument or output content (PII off, tested).
- PII is removed twice: the app defaults `otel_capture_content=false`, and the collector deletes the content attributes as defense in depth.
- Prometheus labels use route templates, never raw paths, so a scanner hitting random URLs cannot explode cardinality (tested).
- Governance audit rows carry the span's `traceparent`, so an audit row joins to its trace.
- Langfuse v4 is events-only: read observations via `/api/public/v2/observations` (the legacy traces API is gone).

## Deployment views

**Local (Docker Compose profiles, `deploy/compose/docker-compose.yml`):**

| Profile | Services | Why separate |
|---|---|---|
| `core` | postgres (pgvector), pgbouncer, redis, rabbitmq, ingest-worker, api, mock-llm, litellm | What the app needs |
| `obs` | otel-collector, prometheus, loki, grafana | Cheap on small machines |
| `llmobs` | clickhouse, langfuse-redis, S3 (SeaweedFS), langfuse-web/worker | Heaviest part; Langfuse needs ClickHouse + its own noeviction Redis + S3 |
| `auth` | keycloak 26.4.2 (`start-dev --import-realm`, realm `pap`) | Only when testing real tokens |
| `full` | everything | Smoke tests |

**Cloud burst (Phase 8, `deploy/terraform/eks` + `deploy/helm/pap`):**

```mermaid
flowchart TB
  LAP[Laptop WSL2: terraform, kubectl, helm, Locust] -->|allowed_cidr only| ALB[AWS ALB via LBC 3.2.0]
  subgraph VPC["VPC, public subnets, no NAT"]
    subgraph EKS["EKS 1.34, standard support, 2x t3.large SPOT, 1 AZ"]
      ARGO[Argo CD 3.2: app 'pap' from git, selfHeal]
      KEDA[KEDA 2.18.1 ScaledObject CPU 60%, 2-6]
      API[pap-api pods, uid 999, read-only rootfs, PDB]
      MOCK[pap-mock-llm]
      RED[Redis]
      PGO[Crunchy PGO 5.8.2: pap-db Postgres 17 + pgvector + PgBouncer + pgBackRest]
      CHAOS[Chaos Mesh 2.7.3 pod-kill schedule]
    end
  end
  ALB --> API
  API --> MOCK
  API --> RED
  API --> PGO
  PGO -->|IRSA web-id| S3B[(S3 pgBackRest repo)]
  ECR[(ECR, immutable tags)] --> API
  SM[Secrets Manager] -->|burst_up.sh copies to k8s Secret| API
  KMS[KMS key: envelope encryption of k8s Secrets] --- EKS
  BUD[AWS Budget, email at 50/100%] --- VPC
```

**GPU box (Phase 7, `serving/`):** one RunPod L40S 46 GB, `vllm serve` natively (RunPod pods are containers, no Docker), Llama-3.1-8B-Instruct served as `local-llm` with the EAGLE-3 draft head, reached through LiteLLM's `local-vllm` alias with fallback to Haiku.
