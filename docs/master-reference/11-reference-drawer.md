# Reference drawer

The small facts you need once in a while and never remember: every endpoint and the scope it needs, every setting and its default, ports, profiles, tables, metric names, model routes, data sources, caches, where each file lives, the full PR history, the house rules, quick fixes for common errors and the housekeeping still open. Everything here was read from the repo; file paths are given so you can check.

## How to use this tab

| If you need | Go to |
|---|---|
| "Which URL, which scope, which status code?" | Endpoints, Scopes and roles, Status codes |
| A setting name or default | Settings |
| A port or what a compose profile starts | Ports and compose profiles |
| A table, a metric or a span name | Database tables, Metrics and traces |
| Which model a route name really calls | LLM routes |
| Where a file or script is | Repo map, Scripts, Config files |
| When something was built | PR history |
| A quick fix for an error | Troubleshooting |
| What is left to tidy up | Housekeeping still open |

## Endpoints

| Service | Method and path | Needs | What it does |
|---|---|---|---|
| api `:8000` | `GET /healthz` | Nothing | Liveness. Never touches a dependency |
| api | `GET /readyz` | Nothing | Readiness: Postgres (through PgBouncer) and Redis, with a timeout; 503 when one is down |
| api | `GET /metrics` | Nothing (hidden from OpenAPI) | Prometheus exposition |
| api | `GET /v1/ping` | Nothing | Traced no-op, used by the smoke to prove span export |
| api | `POST /v1/ingest` | Scope `pap:ingest` | Queues an S3 object for ingest; returns 202 with its `idempotency_key` and `published` |
| api | `POST /v1/chat/stream` | Scope `pap:chat` | SSE chat through the cache, rate limiter and LiteLLM; first event is `meta` with the cache result |
| api | `GET /api/v1/security/audit` | Scope `pap:admin` | Governance audit rows, tenant scoped |
| api | `GET /api/v1/security/approvals`, `GET .../approvals/{id}`, `POST .../approvals/{id}/approve`, `POST .../approvals/{id}/deny` | Scope `pap:admin` | Human approval queue from mcp-rbac-gateway (operator tickets) |
| MCP server `:8001` | `POST /mcp` | MCP JWT, scope `pap:search`, `aud` = the resource URL | Stateless streamable HTTP, JSON responses, Host allowlist; internal only |
| MCP gateway `:8002` | `POST /mcp` | Role token in `X-Sentinel-Token` plus the MCP JWT | mcp-rbac-gateway proxy: policy from `sentinel.yaml`, scans, audit, then forwards to `:8001` |
| A2A app | `GET /.well-known/agent-card.json` | Nothing | The JWS-signed agent card (cache 300 s) |
| A2A app | `GET /.well-known/jwks.json` | Nothing | The card-signing public key |
| A2A app | `POST /a2a/v1` | JWT with scope `pap:agent`, `aud` = that URL | JSON-RPC SendMessage: runs the agent as the token's tenant with the `researcher` role |
| mock-llm (compose only) | `GET /health`, `GET /v1/models`, `POST /v1/chat/completions` | Nothing | OpenAI-compatible fake upstream: `mock`, `mock-flaky`, `mock-slow` |

Routes live in `apps/api/health.py`, `ingest.py`, `chat.py`, `security.py` and `main.py`; `mcp_server/server.py` and `gateway.py`; `agent_a2a/card.py` and `server.py`; `gateway/mock_llm.py`. The MCP server and the A2A app are not in compose. The README gives their run commands, for example `uv run uvicorn --factory mcp_server.app:server_app --port 8001` and `... mcp_server.app:gateway_app --port 8002`.

## Status codes you will see

| Code | From | Meaning |
|---|---|---|
| 202 | `/v1/ingest` | Accepted and queued |
| 400 | `/v1/chat/stream` | Unknown model: it is not in `PAP_LLM_MODELS` |
| 401 | Any scoped route | No bearer token, or an invalid one (bad signature, issuer, audience, expiry or algorithm) |
| 403 | Any scoped route | Valid token, but missing the scope; also LiteLLM admin routes such as `/key/generate` |
| 429 | `/v1/chat/stream` | Rate limit for this tenant and caller; read `Retry-After` |
| 503 | `/readyz`; any scoped route | A dependency is down; or auth is not configured (set `PAP_OIDC_JWKS_URL` or `PAP_OIDC_KEY`) |

Source: `apps/api/auth.py:98-111`, `apps/api/chat.py:107-115`.

## Scopes and roles

**Scopes** (`apps/api/auth.py`, `mcp_server/auth.py`, `agent_a2a/card.py`):

| Scope | Lets you | Issued by |
|---|---|---|
| `pap:chat` | Call `/v1/chat/stream` | Keycloak realm `pap` |
| `pap:ingest` | Call `/v1/ingest` | Keycloak realm `pap` |
| `pap:admin` | Read the audit, approve or deny tickets | Keycloak realm `pap` |
| `pap:search` | Call the MCP server's tools | The MCP token issuer (dev: `http://localhost:9000`) |
| `pap:agent` | Call A2A SendMessage | The A2A caller's issuer |

The Keycloak realm file `deploy/compose/keycloak/pap-realm.json` defines the first three scopes and the client `pap-demo`, whose client_credentials token carries `tenant_id` `demo`.

**Tool roles** (`sentinel.yaml`, default action deny):

| Role | Allowed tools | Extra rules |
|---|---|---|
| `anonymous` | None | The default when no role is bound |
| `researcher` | `search`, `fetch_doc`, `calculator` | `query` at most 500 chars with no control characters; `doc_id` at most 200 chars, no `../` or leading `/` |
| `operator` | Everything a researcher has, plus `create_ticket` | `create_ticket` needs human approval; `title` at most 120 chars with no newlines; `priority` low, medium or high |

The scanner redacts secrets in tool inputs, redacts secrets and PII in tool outputs, strips invisible characters and blocks prompt injection above a 0.7 score. HITL is on with a 300 s timeout and `auto_deny`. Role tokens come from `PAP_MCP_RESEARCHER_TOKEN` and `PAP_MCP_OPERATOR_TOKEN`.

## Settings

All in `apps/api/settings.py`. Every field reads an env var with the `PAP_` prefix (so `rate_limit_rpm` is `PAP_RATE_LIMIT_RPM`), and also reads `.env`. Unknown keys are ignored, but an unknown `env` value is rejected.

| Setting | Default | Notes |
|---|---|---|
| `env` | `local` | One of local, ci, staging, prod |
| `service_name` | `pap-api` | Span and metric service name |
| `log_level` | `INFO` | |
| `database_url` | `postgresql://pap:pap@localhost:6432/pap` | Through PgBouncer (6432), not Postgres (5432) |
| `redis_url` | `redis://localhost:6379/0` | |
| `readiness_timeout_s` | `2.0` | Per dependency check in `/readyz` |
| `otel_exporter_otlp_endpoint` | None | Set it to export spans |
| `otel_capture_content` | `False` | Prompts and completions stay out of traces (PII off) |
| `broker_url` | `amqp://guest:guest@localhost:5672//` | Secret |
| `embedder` | `fastembed` | `hash` is for tests only |
| `embedding_dim` | `384` | Matches the pgvector column |
| `ingest_max_bytes` | `5_000_000` | A bigger S3 object is treated as poison |
| `ingest_max_retries` | `5` | For transient errors; then the job is marked failed and the message goes to `ingest.dlq`. Poison files go there at once |
| `sentinel_config` | `sentinel.yaml` | Tool governance policy |
| `sentinel_audit_db` | `.sentinel/audit.db` | SQLite audit log |
| `oidc_issuer` | `http://localhost:8080/realms/pap` | Keycloak in compose |
| `oidc_audience` | `pap-api` | |
| `oidc_jwks_url` | None | For example `{issuer}/protocol/openid-connect/certs` |
| `oidc_key` | None | Tests and dev: a PEM public key or HS256 secret |
| `oidc_algorithms` | `["RS256"]` | |
| `tool_retrieval_ragmcp` | `False` | Offer only the top-k tools |
| `tool_retrieval_k` | `5` | |
| `mcp_jwt_key` | None | HS256 secret or RS256/ES256 public key |
| `mcp_jwt_algorithms` | `["HS256"]` | |
| `mcp_issuer` | `http://localhost:9000` | |
| `mcp_resource_url` | `http://localhost:8001/mcp` | The token `aud` (RFC 8707) |
| `mcp_allowed_hosts` | `localhost:8001`, `127.0.0.1:8001` | Host header allowlist (DNS rebinding guard) |
| `mcp_upstream_url` | `http://localhost:8001/mcp` | Where the gateway forwards |
| `mcp_approval_token` | None | |
| `llm_api_key` | None | The LiteLLM key |
| `llm_gateway_url` | `http://localhost:4000` | LiteLLM |
| `llm_model` | `agent-default` | |
| `llm_models` | agent-default, agent-fast, mock, mock-flaky, mock-slow | The chat allowlist |
| `rate_limit_rpm` | `60` | Per tenant and caller `sub` |
| `rate_limit_tpm` | `100_000` | |
| `cache_ttl_s` | `3600` | |
| `cache_semantic` | `True` | Needs fastembed; falls back to exact-only without it |
| `cache_semantic_threshold` | `0.9` | |

## Secrets and env files

- **`.env.example`** (copy to `.env`, never commit `.env`): `POSTGRES_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, `LANGFUSE_SALT`, `LANGFUSE_ENCRYPTION_KEY`, `LANGFUSE_NEXTAUTH_SECRET`, `LANGFUSE_INIT_PROJECT_PUBLIC_KEY`, `LANGFUSE_INIT_PROJECT_SECRET_KEY`, `LANGFUSE_INIT_USER_PASSWORD`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `LANGFUSE_OTLP_BASIC_AUTH`, `CLICKHOUSE_PASSWORD`, `LITELLM_MASTER_KEY`. Compose also reads `RABBITMQ_PASSWORD`, which is not in the example and defaults to `pap-dev-only` (as do the Postgres password and the LiteLLM key).
- **GitHub repository secrets:** `ANTHROPIC_API_KEY` (eval-agent, eval-gate, eval-retrieval, eval-security) and `GROQ_API_KEY` (eval-retrieval).
- **Test-only env:** `PAP_TEST_DATABASE_URL`, `PAP_TEST_BROKER_URL`, `PAP_TEST_REDIS_URL`.
- **LiteLLM env:** `ANTHROPIC_API_KEY`, `VLLM_API_BASE`, `MOCK_LLM_BASE` (read by `gateway/litellm.yaml`).
- **AWS burst:** credentials go in `~/pap-burst.env` (mode 600) on your machine, never in the repo; see `docs/runbooks/aws-burst.md`.
- **Dev-only credentials** that are safe to see: the Keycloak realm file and the `pap-dev-only` compose defaults. The settings default for `broker_url` is `guest:guest`, which compose overrides.

## Ports and compose profiles

Every host port binds to `127.0.0.1` only. File: `deploy/compose/docker-compose.yml`.

| Port | Service | Profile |
|---|---|---|
| 8000 | api | core |
| 5432 | Postgres 17 + pgvector | core, llmobs |
| 6432 | PgBouncer | core |
| 6379 | Redis | core |
| 5672, 15672 | RabbitMQ AMQP, management UI | core |
| 8080 | Keycloak | auth |
| 4318, 8888 | OTel collector OTLP/HTTP, collector's own metrics | obs |
| 9090 | Prometheus | obs |
| 3100 | Loki | obs |
| 3001 | Grafana (container port 3000) | obs |
| 3000 | Langfuse web | llmobs |
| none | ingest-worker, mock-llm, LiteLLM (`:4000` inside the network), SeaweedFS S3, ClickHouse, langfuse-redis | various |

| Profile | Starts |
|---|---|
| `core` | postgres, pgbouncer, redis, rabbitmq, ingest-worker, api, mock-llm, litellm, s3 |
| `obs` | otel-collector, prometheus, loki, grafana |
| `llmobs` | postgres, s3, clickhouse, langfuse-redis, s3-init, langfuse-worker, langfuse-web |
| `auth` | keycloak |
| `full` | All of the above |

Outside compose: MCP server `:8001`, MCP gateway `:8002`, and vLLM on the GPU box (reached through `VLLM_API_BASE`).

## Database tables

Ours, created with `CREATE TABLE IF NOT EXISTS` at startup. Every primary key starts with `tenant_id`.

| Table | Created in | Key columns | Indexes |
|---|---|---|---|
| `chunks` | `retrieval/store.py:24` | `tenant_id, chunk_id`; `doc_id`, `ord`, `content`, `context`, `embedding vector(384)`, generated `tsv` | HNSW on `embedding` (cosine, m 16, ef_construction 64), GIN on `tsv`, btree on `(tenant_id, doc_id)` |
| `ingest_jobs` | `apps/ingest/jobs.py:14` | `tenant_id, idempotency_key`; `bucket`, `object_key`, `status` (queued, running, done, failed), `attempts`, `chunks`, `error` | Primary key |
| `agent_memory` | `agent/memory.py:82` | `tenant_id, id`; `title`, `content`, `outcome` (success or failure), `source`, `embedding` | `tenant_id` |
| `agent_tickets` | `agent/tools.py:117` | `tenant_id, id`; `title`, `body`, `priority` | Primary key |

Created by libraries: LangGraph's Postgres checkpointer makes `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and `checkpoint_migrations`. `deploy/compose/postgres/init.sql` only enables the `vector` extension and creates the `langfuse` database. The governance audit is SQLite, not Postgres.

## Metrics and traces

**Prometheus metrics** (`apps/api/telemetry.py:16-20`, `apps/api/chat.py:32-34`):

| Metric | Type | Labels or meaning |
|---|---|---|
| `pap_http_requests_total` | Counter | `method`, `route` (the template), `status` |
| `pap_http_request_duration_seconds` | Histogram | `method`, `route` |
| `pap_chat_streams_total` | Counter | `outcome` of each chat stream |
| `pap_llm_cache_total` | Counter | `result` of each cache lookup |
| `pap_rate_limited_total` | Counter | `limit` that refused the request (RPM or TPM) |

Route templates, not raw paths, are the labels, so ids in URLs cannot blow up cardinality (tested in `tests/test_telemetry.py`).

**Spans** use the OpenTelemetry GenAI conventions: `chat {model}` for a model call (with a separate `chat` span for the quarantined reader), `execute_tool {name}` for a tool call, with `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.tool.name` and `gen_ai.tool.call_id`. Our own attributes: `pap.tenant_id`, `pap.agent`, `pap.guardrail.quarantine`, and `pap.ingest_document` for ingest. Probes are not traced.

**Dashboards:** Grafana provisions `deploy/compose/grafana/dashboards/pap-api.json` (uid `pap-api`). The OTel collector config is `deploy/compose/otel/config.yaml`. Langfuse receives the same traces over OTLP when `llmobs` is up.

## LLM routes

From `gateway/litellm.yaml`. The app only ever asks LiteLLM for a route name.

| Route name | Really calls | Falls back to |
|---|---|---|
| `agent-default` | Claude Sonnet 5.5 through the Anthropic API | `agent-fast` |
| `agent-fast` | Claude Haiku 5.5 through the Anthropic API | |
| `local-vllm` | `hosted_vllm/local-llm` at `VLLM_API_BASE` (the mock in compose) | `agent-fast` (delete that line to fail closed when the GPU box is down) |
| `mock` | The mock server | |
| `mock-flaky` | The mock, always 503 | `mock` |
| `mock-slow` | The mock, 0.2 s pause per chunk | |

Router: one retry. LiteLLM's own cache is off and message logging is off, because our cache is tenant-scoped and prompts may hold PII.

## Datasets and caches

| Data | Source | Used by |
|---|---|---|
| SciFact (BEIR) | Hugging Face, with a fallback mirror at TU Darmstadt (UKP) | `evals/retrieval/scifact.py` |
| HotpotQA | Hugging Face datasets-server rows API | `evals/agent/hotpot.py` |
| Human correctness labels | `evals/labels/hotpot_correctness.csv` (with a README) | Judge kappa |
| Gate baseline | `evals/baselines/agent_off.json` (per question) | eval-gate |
| Injected-doc suite | `evals/security/suite.py` | eval-security |
| Tool catalog | `evals/tools/catalog.py` | eval-tools |

Caches under `.cache/` (git-ignored, saved by CI between runs): `agent_llm` (content-addressed agent responses), `security_llm`, `contexts` (contextual-retrieval context strings), `hotpot`, `beir`, `fastembed` (model files) and `aws`. Deleting a cache only costs a re-download or, for the LLM caches, real model spend.

## Repo map

| Path | Holds |
|---|---|
| `apps/api/` | FastAPI app: `main.py` (factory), `auth.py`, `chat.py`, `health.py`, `ingest.py`, `security.py`, `settings.py`, `telemetry.py` |
| `apps/ingest/` | Celery app, enqueue, job table, tasks |
| `agent/` | LangGraph agent: `graph.py`, `state.py`, `runner.py`, `model.py`, `tools.py`, `governance.py`, `memory.py`, `compaction.py`, `reflection.py`, `tool_retrieval.py`, `telemetry.py` |
| `retrieval/` | `chunking.py`, `contextual.py`, `embedding.py`, `fusion.py` (RRF), `rerank.py`, `store.py` (pgvector), `pipeline.py`, `types.py` |
| `guardrails/` | `pii.py`, `spotlight.py`, `taint.py`, `policy.py` |
| `gateway/` | LiteLLM client, tenant cache, rate limiter, cache test pairs, mock LLM, `litellm.yaml` |
| `mcp_server/` | MCP server, auth, gateway wiring, ASGI factories |
| `agent_a2a/` | Signed card and the A2A server |
| `serving/` | vLLM `serve.sh`, `vllm.env`, `bench.py`, `run_all.sh`, `results/` |
| `evals/` | `agent/`, `retrieval/`, `security/`, `tools/`, `gate.py`, `gate.toml`, `judge.py`, `trajectory.py`, `labels/`, `baselines/` |
| `loadtest/` | `locustfile.py` and how to run it |
| `deploy/compose/` | Compose file plus grafana, keycloak, otel, postgres, prometheus config |
| `deploy/helm/pap/` | Chart: api, deps, ingress, postgres, KEDA `scaledobject`; `values.yaml`, `values-eks.yaml` |
| `deploy/terraform/` | `eks/` (the burst that ran) and `k3s/` (a cheaper k3s-on-EC2 alternative from ADR 014, with a dead man's switch) |
| `deploy/argocd/`, `deploy/chaos/`, `deploy/pgbackrest/` | Argo CD Application, pod-kill experiment, restore cluster and drill |
| `deploy/litellm/` | Pinned LiteLLM image |
| `deploy/results/p8.3/` | Evidence from the EKS run |
| `scripts/` | Smokes, benches, burst scripts, manifest check, token chart |
| `tests/` | See the Testing and CI tab |
| `docs/` | Spec, tasks, ADRs, runbooks, results, costs, handoff, this reference |

## Scripts

| Script | Does | Safe to run? |
|---|---|---|
| `compose_smoke.sh [--llmobs]` | Boots the stack and asserts it end to end | Yes, local |
| `keycloak_smoke.sh` | Token from Keycloak, api accepts it | Yes, after the smoke |
| `bench_probes.py`, `bench_agent.py`, `bench_governance.py`, `bench_mcp.py`, `bench_gateway.py` | Latency numbers | Yes, local |
| `token_chart.py` | Mermaid chart of context size, compaction off vs on | Yes |
| `check_manifests.sh` | helm lint, render, kubeconform | Yes |
| `burst_preflight.sh` | Read-only AWS checks | Yes, free |
| `burst_up.sh` | Creates the EKS stack | **Spends money**, asks for confirmation, runs preflight first |
| `burst_destroy.sh` | Deletes load balancers and volumes first, then Terraform, then checks the bill | Run after every burst |

## Config files

| File | Why it exists |
|---|---|
| `pyproject.toml` | Dependencies, ruff (line length 100, rules E F W I B UP S ASYNC RUF), mypy strict with the Pydantic plugin, pytest options |
| `uv.lock` | The exact versions; every install uses `--frozen` |
| `.env.example` | The keys `.env` needs |
| `.pre-commit-config.yaml` | Local hooks: ruff, ruff-format, mypy |
| `.gitattributes` | `*.sh eol=lf` |
| `.dockerignore`, `Dockerfile` | The api image |
| `sentinel.yaml` | Tool roles and scanner policy |
| `evals/gate.toml` | Eval gate rules |
| `gateway/litellm.yaml` | Model routes and fallbacks |
| `serving/vllm.env` | vLLM flags (pinned in the SPEC) |
| `deploy/compose/keycloak/pap-realm.json` | The dev realm |
| `CLAUDE.md` | Rules for every Claude thread on this repo |

## Docs map

| File | Read it for |
|---|---|
| `docs/SPEC.md` | The binding spec and version pins |
| `docs/TASKS.md` | The task list per phase and its checkpoints |
| `docs/handoff.md` | What the last thread did and what is next |
| `docs/RESULTS.md` | Every measured number, with commit and machine |
| `docs/COSTS.md` | Every thread's spend, one row each |
| `docs/adr/001` to `014` | Why each choice was made |
| `docs/runbooks/vllm.md`, `aws-burst.md` | Step by step for the two paid, human-run phases |
| `docs/master-reference/` | This reference, one file per tab |

ADRs: 001 runtime and observability stack, 002 retrieval, 003 ingestion, 004 agent graph, checkpointing, budgets and HITL, 005 compaction, memory and reflection, 006 tool governance, 007 stateless MCP server, 008 A2A and tool retrieval, 009 guardrails and OIDC, 010 plan/data separation and tool policy, 011 LLM gateway, 012 eval gate, 013 vLLM serving, 014 AWS burst.

## PR history

All merged by you after review. Dates are merge dates, India time.

| PR | Date | What |
|---|---|---|
| #1 | 2026-11-27 | Phase 0: skeleton (FastAPI, probes, OTel, compose profiles, Langfuse v4, CI) |
| #2 | 2026-11-27 | Phase 1A: hybrid + contextual retrieval and the SciFact ablation |
| #3 | 2026-11-27 | Phase 1B: S3, RabbitMQ, Celery ingest with DLQ and idempotency |
| #4 | 2026-11-27 | Phase 2A: LangGraph loop, Postgres checkpointer, budgets, HITL |
| #5 | 2026-11-27 | Phase 2B: compaction, experience memory with admission gate, grounded reflection |
| #6 | 2026-11-27 | Phase 3A: tool governance with mcp-rbac-gateway |
| #7 | 2026-11-27 | Phase 3B: stateless MCP server behind the gateway |
| #8 | 2026-11-27 | Phase 3C: signed A2A card + JSON-RPC, tool retrieval |
| #9 | 2026-11-27 | Phase 5A: OIDC auth, PII at the graph edges, spotlighting, injected-doc suite |
| #10 | 2026-11-27 | Phase 5B: plan/data separation + taint, step and trace policy |
| #11 | 2026-11-27 | Phase 5B Haiku security numbers |
| #12 | 2026-11-27 | Phase 4: LLM gateway (LiteLLM, rate limits, tenant cache, SSE, load test) |
| #13 | 2026-11-27 | eval-agent gates the shipped config, reports memory arms |
| #14 | 2026-11-27 | Phase 6A: trajectory evals, MAST tags, judge + kappa, paired-bootstrap gate |
| #15 | 2026-11-27 | Lower eval spend caps, record the GEPA cut |
| #16 | 2026-11-27 | Human labels as CSV, judge kappa, per-question baseline |
| #17 | 2026-11-27 | Judge kappa 0.827, per-question baseline |
| #18 | 2026-11-27 | Agent graph behind the gateway cache and limiter; Keycloak profile |
| #19 | 2026-11-27 | Phase 7.1-7.2: vLLM config, streaming bench, runbook (ADR 013) |
| #20 | 2026-11-27 | vLLM 0.34 flag fix, no-Docker launch, `run_all.sh` |
| #21 | 2026-11-27 | Phase 8: AWS burst as code and runbook (nothing applied) |
| #22 | 2026-11-28 | Runbook fixes + L40S vLLM results |
| #23 | 2026-11-28 | L40S results, 4 arms (merged into the #22 branch) |
| #24 | 2026-11-28 | Burst preflight and runbook fixes before the first AWS run |
| #25 | 2026-11-29 | Numeric `runAsUser` so pods start on EKS |
| #26 | 2026-11-29 | EKS burst results |
| #27 | 2026-11-29 | AWS bill ($0.64 month to date) and two runbook notes |
| #28 | 2026-11-29 | Master reference, 8 tabs |
| #29 | 2026-11-30 | Tech stack tutor, tab 9 |

## House rules and conventions

From `CLAUDE.md` and how the work was actually run:

- **Read first:** `docs/handoff.md`, `docs/TASKS.md`, `docs/SPEC.md`, `docs/adr/`, `docs/RESULTS.md`. If they disagree, stop and ask.
- **One phase per branch and PR.** Never merge, force-push or change scope without asking. You merge.
- **Pins in the SPEC are binding.** Changing one needs an ADR.
- **Labels for honesty:** NOT MEASURED (not run), UNVERIFIED (ran, but not confirmed against an independent check), ESTIMATE (a cost or number worked out, not billed or measured). Never claim something works unless it ran.
- **Never skip, weaken or xfail a test** to get green without asking.
- **Security defaults:** no secrets in code, PII off in traces, tenant id in every query and cache key.
- **Environment:** no GPU and no cloud credentials in the Claude sandbox, so vLLM is mocked behind LiteLLM and AWS is runbooks that you run.
- **Every thread ends** with an updated `docs/handoff.md` and one `docs/COSTS.md` row.
- **Commits** end with a `Co-Authored-By` line and a `Claude-Session` link; PR bodies start with the project attribution comment and end with the Claude Code footer.
- **The gate** (ruff, format, mypy, pytest) must be green before any push.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Compose says the env file is missing | No `.env` | `cp .env.example .env` and fill it |
| The Langfuse services will not come up | The `llmobs` profile needs about 4 GB of free RAM | Free memory, or run the smoke without `--llmobs` |
| Every scoped call returns 503 "auth not configured" | Neither `PAP_OIDC_JWKS_URL` nor `PAP_OIDC_KEY` is set | Set one. Compose sets the JWKS URL to Keycloak, so also start the `auth` profile there |
| 401 with a token you just got | Issuer, audience, algorithm or key does not match | Compare the token's `iss` and `aud` with `PAP_OIDC_ISSUER` and `PAP_OIDC_AUDIENCE` |
| 403 "missing scope" | The token lacks the scope | Ask Keycloak for `pap:chat`, `pap:ingest` or `pap:admin` |
| 400 "unknown model" | Model not in the allowlist | Use a name from `PAP_LLM_MODELS` |
| 429 with `Retry-After` | RPM or TPM limit for this tenant and caller | Wait, or raise `PAP_RATE_LIMIT_RPM` and `PAP_RATE_LIMIT_TPM` locally |
| Semantic cache never hits | fastembed not available | It falls back to exact-only by design; install the model or accept exact hits |
| Integration tests all "skipped" | `PAP_TEST_DATABASE_URL` not set | Set it (see the Testing and CI tab) |
| Gateway tests skipped locally | No Redis | Install `redis-server` or set `PAP_TEST_REDIS_URL` |
| `ruff format --check` fails on a docs-only change | ruff formats Python blocks inside Markdown | `uv run ruff format docs/` and review the diff |
| Monday's security run is red with no code change | A new CVE was published | Bump the package; write an ADR if it is a SPEC pin |
| Shell script fails with a bad interpreter error | CRLF line endings | Keep LF (`.gitattributes` enforces it on checkout) |
| Pods stuck on EKS with a non-root error | A non-numeric image user | Use a numeric `runAsUser` (fixed in PR #25) |
| vLLM disappears from the GPU box after `uv run` | `uv run` re-synced the project venv | Keep vLLM in its own venv, as the runbook says |

## Housekeeping still open

- **Deactivate the `pap-burst` AWS access key.** The burst is over and the stack is destroyed, but the key still exists. Do it in the IAM console. Only you can.
- **`docs/TASKS.md` statuses are stale.** Many finished tasks still say REVIEW or IN REVIEW, though their PRs are merged. Worth a small docs PR to flip them to DONE.
- **The pre-commit mypy hook checks fewer packages than CI** (`apps retrieval evals` vs nine). Widen it if you want local hooks to catch what CI catches.
- **No coverage number exists.** Adding `pytest-cov` would give one, at the cost of a new dependency.

## Accounts and services this project used

| Service | For | Spend |
|---|---|---|
| GitHub Actions | All CI | Free tier |
| Anthropic API | Evals (Haiku), the judge, `agent-default` and `agent-fast` routes | Cents per run, capped per workflow |
| Groq | Contextual retrieval contexts in eval-retrieval | Free tier, too rate-limited for the evals in general |
| RunPod | One L40S for the Phase 7 vLLM benchmark | See `docs/COSTS.md` |
| AWS | One-day EKS burst on 2026-11-28 | $0.64 month to date on the bill |

The full per-thread ledger is in `docs/COSTS.md`, and the summary is in the Interview kit tab.
