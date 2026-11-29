# prod-agent-platform

A production-grade agentic RAG platform, built phase by phase with tests, a measured number and an ADR per phase.
Every claim here links to a CI run or a row in [docs/RESULTS.md](docs/RESULTS.md).

| Phase | Scope | Status | Headline result |
|---|---|---|---|
| 0 | Skeleton: FastAPI, probes, OTel, Prometheus/Grafana/Loki, Langfuse v4, compose, CI | done (#1) | `/healthz` p50 1.41 ms |
| 1 | Ingestion (Celery+DLQ), contextual retrieval, hybrid pgvector+FTS, rerank, ablation | done (#2, #3) | Filtered recall@10 0.015 → 0.845 with iterative HNSW scan; contextual retrieval gave no gain |
| 2 | LangGraph agent, Postgres checkpointer, budgets, HITL, gated experience memory | done (#4, #5, #13) | Async checkpoints lost 8/30 runs on SIGKILL, sync 0/30; memory did not replicate, ships off |
| 3 | Tool governance (mcp-rbac-gateway), MCP 2026-07-28 (stateless) server behind the gateway, A2A v1 card, tool retrieval | done (#6, #7, #8) | About 2 ms per governed tool call; tool specs −94% at 163 tools |
| 4 | LiteLLM gateway, rate limits, exact+semantic cache, SSE, Locust | done (#12, #18) | First token 5 ms on an exact cache hit vs 87 ms on a miss |
| 5 | Guardrails: PII, injection suite, plan/data separation, step+trace checks | done (#9, #10, #11) | Haiku injection success 30% → 0% with plan/data separation |
| 6 | Evals, judge calibration, MAST tagging, CI eval gate (GEPA cut) | done (#14-#17) | Judge kappa 0.827 vs 100 human labels; gate enforced in CI |
| 7 | vLLM serving benchmarks (human-run on rented GPU) | done (#19, #20, #22, #23) | 97 → 1,103 tokens/s at 32 concurrent (prefix caching + EAGLE-3, L40S) |
| 8 | AWS burst: Terraform, EKS, KEDA, Argo CD, restore drill (human-run) | done (#21, #24-#27) | 230 req/s, p95 390 ms, 0 failures; 0.24% failed under pod-kill chaos; restore passed; $0.64 bill |

**Master reference:** [docs/master-reference/](docs/master-reference/README.md) explains the whole project in 11 chapters: architecture, every phase, research results, war stories, decisions, an interview kit, a tutor for each tool, testing and CI, and a reference drawer of endpoints, settings, ports and fixes.

## Security architecture: tool governance

Every tool call the agent makes passes through [mcp-rbac-gateway](https://github.com/pavankalyan-Maturi/mcp-rbac-gateway) (imported as `mcp_rbac_gateway`), configured by [`sentinel.yaml`](sentinel.yaml). Details are in [ADR 006](docs/adr/006-tool-governance.md).

```
model proposes a tool call
   │
   ▼
route ── needs approval per sentinel.yaml? ──► approve: LangGraph interrupt (Postgres checkpoint)
   │                                              │  resume {"approved", "approver"}
   ▼                                              ▼
act ── Governance.execute(role, tenant, args) ─────────────────────────────────────────┐
   │   1. policy: role allowlist, argument regex / length / allowed values             │
   │   2. input: secret redaction, prompt-injection scan                                │
   │   3. approval: the graph's approver, or /api/v1/security/approvals (broker)        │
   │   4. tool runs with the redacted arguments                                         │
   │   5. output: secret + PII redaction, prompt-injection score ≥ 0.7 → blocked         │
   │   6. audit row in SQLite: role, tool, decision, approver, tenant, call id, trace   │
   ▼                                                                                    │
observation for the model: the tool's redacted output, or a structured denial ◄─────────┘
  error: tool_denied {"tool", "decision", "reason", "retry": false, "hint"}
```

- **Roles.** Every run carries a `role` that the caller sets, as with `tenant_id`; the model never sets it.
  - `researcher` is read-only: search, fetch_doc and calculator.
  - `operator` adds `create_ticket`, which always needs a human.
  - With no role, every tool is denied (`default_action: deny`).
  - The model is only offered the tools its role allows.
- **Approvals.** The policy decides what needs a human, and the graph's checkpointed pause does the waiting, so a pending approval survives restarts. Calls made outside the graph wait on the gateway's approval broker.
- **API.** Both endpoints need an OIDC access token with scope `pap:admin` ([ADR 009](docs/adr/009-guardrails-and-auth.md)); with no `PAP_OIDC_JWKS_URL`/`PAP_OIDC_KEY` they answer 503:
  - `GET /api/v1/security/approvals`, `POST …/{id}/approve|deny`
  - `GET /api/v1/security/audit` (the token's tenant only)
- `POST /v1/ingest` needs scope `pap:ingest`; the tenant comes from the token's `tenant_id` claim.
- **Cost.** About 2 ms per tool call (RESULTS, Phase 3A).

## MCP server

`mcp_server/` serves the retrieval tools (`search`, `fetch_doc`) over MCP. It speaks spec 2026-07-28 (stateless Streamable HTTP), and 2025-era clients still work directly against it. Details are in [ADR 007](docs/adr/007-mcp-server.md).

```
agent / MCP client ──► gateway :8002  (mcp-rbac-gateway StatelessHttpProxy, sentinel.yaml)
   Authorization: Bearer <OAuth JWT>       role from X-Sentinel-Token, policy, redaction,
   X-Sentinel-Token: <role token>          injection scan, header/body check, audit
                                    ──► MCP server :8001 (internal)
                                           tenant from the JWT `tenant_id`, aud = resource URL
```

```bash
PAP_MCP_JWT_KEY=... uv run uvicorn --factory mcp_server.app:server_app --port 8001
PAP_MCP_APPROVAL_TOKEN=... PAP_MCP_RESEARCHER_TOKEN=... \
  uv run uvicorn --factory mcp_server.app:gateway_app --port 8002
```

## A2A

`agent_a2a/` exposes the agent over A2A 1.0 (JSON-RPC). Details are in [ADR 008](docs/adr/008-a2a-and-tool-retrieval.md).

- **The signed card** is at `/.well-known/agent-card.json`. It is signed with JWS ES256, and the public key is at `/.well-known/jwks.json`. Clients should verify it with `agent_a2a.card.verifier_from_jwks(..., trusted_jku=...)`.
- **`POST /a2a/v1`** runs the agent as the tenant in the caller's JWT (`aud` = that URL, scope `pap:agent`). Callers get the read-only `researcher` role, and tool calls stay governed by sentinel.yaml.
- **Tool retrieval** (`PAP_TOOL_RETRIEVAL_RAGMCP`, off by default) offers the model only the top-k relevant tools once there are many.

## Run it
```bash
uv sync --frozen && uv run pytest -q
cp .env.example .env
docker build -t pap-api:dev .
scripts/compose_smoke.sh            # core + obs
scripts/compose_smoke.sh --llmobs   # + Langfuse v4 (needs ~4 GB RAM free)
```
API :8000, Grafana :3001, Prometheus :9090, Langfuse :3000 (all bound to 127.0.0.1).

Spec: [docs/SPEC.md](docs/SPEC.md) · Tasks: [docs/TASKS.md](docs/TASKS.md) · ADRs: [docs/adr](docs/adr)
