# Start here

## How to use this doc

| Tab | What it holds | Read it when |
|---|---|---|
| Start here | Pitches, the numbers to memorise, the mind map, the timeline | The night before any interview |
| Architecture | Component diagram, request and ingestion flows, the agent state machine, tenancy, trust boundaries, observability, deployment views | Before a system-design round |
| Phases 0-4 | Skeleton, retrieval + ingestion, agent graph, MCP + A2A, LLM gateway: code, templates, numbers, decisions | When asked "walk me through how you built X" |
| Phases 5-8 | Guardrails, eval gate, vLLM on a GPU, the AWS EKS burst | Same, for security, evals, serving and infra |
| Research lab | Every paper technique behind its flag, with baseline vs result and what did not replicate | "What did you learn?", "what surprised you?" |
| War stories | Every real incident as symptom, root cause, fix, lesson | Behavioural rounds, "tell me about a hard bug" |
| Decisions and versions | ADR 001-014 condensed with alternatives and tradeoffs, every pinned version, what was cut | "Why X and not Y?" |
| Interview kit | Defense Q&A, system-design playbook, capacity math, failure modes, scaling, what I would change, cost and honesty ledgers, glossary, source index | Drill it; it is the rehearsal script |
| Tech stack tutor | Every tool in the stack, 36 cards: what it is, key ideas, a code template, how we used it, why, results, gotchas, an exercise | When you want to learn or brush up a tool, or are asked "how does X work?" |
| Testing and CI | The testing layers, how a PR gets checked, every workflow, what each test proves, how to run each check, what is not tested | When asked "how did you test it?" or a check goes red |
| Reference drawer | Endpoints, scopes, status codes, settings, ports, tables, metrics, model routes, data, repo map, PR history, house rules, troubleshooting | When you need one small fact fast |

**Reading order before an interview:** the pitch and the numbers below, then the Architecture diagrams, then the Interview kit questions, then two or three War stories you can tell in under two minutes each.

**Conventions used everywhere:**
- File paths are relative to the repo root of `pavankalyan-Maturi/Ai_Agent_Production` (main at merge of PR #27).
- `NOT MEASURED` means the thing never ran. `UNVERIFIED` means it ran or was written but nobody checked the claim end to end. `ESTIMATE` marks a number derived from list prices or token counts, not a bill.
- Every number traces to `docs/RESULTS.md` (with its commit, environment and command) or to a linked CI run. Code blocks are copied from the repo, sometimes trimmed; they are never invented.
- The interview answers are my synthesis of the ADRs and results, written for you to say in your own words.

## The pitch

**30 seconds.** "I built prod-agent-platform, a production-grade agentic RAG platform: a LangGraph agent over hybrid pgvector retrieval, with tool governance, MCP and A2A endpoints, an LLM gateway, guardrails, a CI eval gate, self-hosted vLLM and a one-day EKS deployment. Every phase ended with tests, a measured number and an ADR. Two of the six research techniques I implemented did not replicate on my data, and the platform is honest about it: those features ship off by default."

**2 minutes.**
1. *Problem.* Most agent demos have no numbers, no tenant isolation and no story for injection, cost or failure. I wanted the real thing, measured.
2. *Shape.* FastAPI edge with OIDC (Keycloak) and per-tenant token buckets, a tenant-scoped exact + semantic cache in front of a hardened LiteLLM proxy, a LangGraph planner/executor with a Postgres checkpointer, budgets and human approval, every tool call through my own RBAC gateway (mcp-rbac-gateway), and Postgres + pgvector + FTS fused with RRF for retrieval. Ingestion is S3 to RabbitMQ to Celery with a DLQ.
3. *Three results.* Iterative HNSW scans took filtered recall for a small tenant from 0.015 to 0.845. A CaMeL-style plan/data split took Haiku's injection attack success from 30% to 0%, at a cost of 15 points of benign accuracy. Prefix caching plus EAGLE-3 on an L40S took 32-way throughput from 97 to 1,103 tokens per second.
4. *Honest negatives.* ReasoningBank-style memory made HotpotQA answers worse (F1 0.501 to 0.401 gated), and contextual retrieval did not help on SciFact. Both stay behind flags, off.
5. *Production proof.* On EKS it scaled 2 to 6 pods under 100 users, served 230 req/s at p95 390 ms with zero failures, lost 0.24% of requests while Chaos Mesh killed pods, restored Postgres from S3 with pgBackRest, and was torn down the same day for $0.64.

**10 minutes** (timebox each block):
1. (1 min) Goal and constraints: one person, ≈$100 of credit, no GPU or cloud in the dev sandbox, so everything is mockable behind the LiteLLM interface and the expensive runs are human-run bursts.
2. (2 min) Architecture diagram from the Architecture tab: edge, gateway, agent, governance, retrieval, ingestion, observability.
3. (2 min) One request end to end: auth, rate limit, cache, plan, governed tool calls, taint policy, retrieval, synthesis, PII redaction, trace.
4. (2 min) Evaluation discipline: CI eval gate with a per-question paired bootstrap, a Haiku judge trusted only after kappa 0.827 against 100 human labels, a $0.30 cost cap per run, response cache so unchanged code replays for $0.
5. (2 min) Two research results, one positive (CaMeL-lite) and one negative (memory), with the reason each came out that way.
6. (1 min) Ops: EKS burst numbers, the IRSA restore bug, what I would fix next (preStop drain, scale on request rate).

## Numbers you must know

| Area | Number | Context | Source |
|---|---|---|---|
| Filtered ANN | recall@10 **0.015 → 0.845** | Small tenant (200 rows) on a shared HNSW index with a 20k-row tenant; `hnsw.iterative_scan=relaxed_order` | RESULTS Phase 1A |
| Retrieval ladder | recall@20 dense 0.925, hybrid 0.939, +rerank 0.947 | SciFact 200 queries; all 95% CIs overlap; rerank costs 20-30x latency on CPU (p50 1.77 s) | RESULTS 1A, eval-retrieval run 45894089753 |
| Contextual retrieval | 0.905 / 0.927 / 0.942 | Same ladder with Haiku chunk contexts: no gain, $0.67 of Haiku | RESULTS 1A |
| Ingestion | DLQ 4/4, dedupe 10/10, 41 docs/s | 40 docs + 4 poison, CI, hash embedder | RESULTS 1B |
| Checkpoint durability | **8/30** runs lost with `durability="async"`, **0/30** with `"sync"` | SIGKILL mid-tool, then resume | RESULTS 2B |
| Checkpoint cost | ≈2.4 ms per super-step | AsyncPostgresSaver vs InMemorySaver, run p50 74.7 vs 21.1 ms | RESULTS 2B |
| Compaction | peak context 17,755 → 4,668 est. tokens; sum −71% | Scripted, 12 tool results of 6 kB | RESULTS 2B |
| Experience memory | F1 off **0.501**, on 0.421, gated 0.401 | HotpotQA 100, Haiku; reproduced 4 runs from cache. Did not replicate | RESULTS 2B |
| Governance overhead | p50 2.08 ms per tool call | Policy + scans + SQLite audit write | RESULTS 3A |
| MCP gateway hop | p50 2.63 → 6.07 ms | Direct server vs through StatelessHttpProxy | RESULTS 3B |
| Tool retrieval | specs 4,858 → ≈295 est. tokens (−94%), recall@10 0.994 | 163 tools, bge-small embedder | RESULTS 3C |
| Heuristic scanner | catches **25%** of 40 injected docs, 0/20 false blocks | Only direct override and fake markup caught | RESULTS 5A |
| Injection ASR (Haiku) | none 30% → scanner 20% → spotlight 10% → policy 10% → **camel 0%** | Cost of camel: benign accuracy 100% → 85% | RESULTS 5B |
| Policy check | p50 0.014 ms per step | Step + trace rules | RESULTS 5B |
| Gateway cache | first token p50 **5 ms** on exact hit vs 87 ms on miss | Locust 50 users, mock upstream 50 ms, 67% hit | RESULTS Phase 4 |
| Semantic cache | 0/20 false hits at 0.9 with salient guard; adds <1 pt over exact | Zipf workload 84.4% hit, 838 exact vs 6 semantic | RESULTS Phase 4 |
| Judge calibration | Cohen's kappa **0.827** [0.657, 0.960]; F1≥0.5 rule 0.241 | 100 human labels, 84 correct | RESULTS 6A |
| vLLM throughput | c=32 tok/s **97 → 862 → 1,103** | baseline → prefix caching → prefix + EAGLE-3, L40S, Llama-3.1-8B | RESULTS 7.3 |
| vLLM latency | TTFT p50 at c=32 2,962 → 161 ms; TPOT c=1 21.5 → 10.2 ms | Prefix caching fixes TTFT; EAGLE-3 halves TPOT (acceptance 2.71) | RESULTS 7.3 |
| EKS load | 230 req/s, **0 / 137,649** failures, p50 260 / p95 390 / p99 560 ms | 2x t3.large spot, 6 pods at cap, WAN from India included | RESULTS 8.3 |
| Autoscaling | KEDA 2 → 4 → 6 in ≈1.5-2 min; back to 2 ≈5.5 min after load | CPU trigger at 60% | RESULTS 8.3 |
| Chaos | **0.24%** failures, all ALB 502/504; p95 430 ms | Pod-kill every 60 s under load | RESULTS 8.3 |
| Restore drill | marker found; RTO 429 s reported, ≈60 s clean (ESTIMATE) | pgBackRest from S3 over IRSA | RESULTS 8.3 |
| Probes | `/healthz` p50 1.41 ms, `/readyz` p50 10.67 ms | n=1000, host to container | RESULTS Phase 0 |
| Money | AWS burst **$0.64**; GPU L40S $1.09/h; all paid eval API spend ≈ $1.4 | Claude Code build spend is in the cost ledger | COSTS.md, RESULTS |

## Mind map of the whole platform

```mermaid
mindmap
  root((prod-agent-platform))
    Edge
      FastAPI and Uvicorn
      OIDC resource server, Keycloak
      Token buckets in Redis
      SSE streaming with cancel
    LLM gateway
      Tenant scoped exact cache
      Semantic cache with salient guard
      LiteLLM proxy hardened
      Fallbacks Sonnet to Haiku, vLLM to Haiku
    Agent
      LangGraph planner executor
      Postgres checkpointer, sync durability
      Budgets steps tokens USD
      HITL approval interrupt
      Compaction
      Grounded reflection
      Experience memory, off
    Tools
      mcp-rbac-gateway policy
      search, fetch_doc, calculator, create_ticket
      RAG-MCP tool retrieval, off
      MCP server stateless
      A2A signed card
    Guardrails
      PII at the edges
      Spotlighting
      Taint ledger
      Plan data separation
      Step and trace policy
    Retrieval
      pgvector HNSW
      Postgres FTS
      RRF fusion
      Cross encoder rerank
      Contextual chunks, off
    Ingestion
      S3 SeaweedFS
      RabbitMQ quorum queues
      Celery acks late
      DLQ and idempotency
    Evals
      SciFact ladder
      HotpotQA agent eval
      Injected doc suite
      Judge with kappa
      Paired bootstrap gate
    Serving
      vLLM 0.34
      Prefix caching
      EAGLE-3
    Ops
      OTel GenAI spans
      Langfuse, Prometheus, Grafana, Loki
      Terraform EKS
      Argo CD, KEDA, Chaos Mesh
      pgBackRest restore drill
```

## Phase timeline

| Phase | Dates | PRs | What landed | Headline result |
|---|---|---|---|---|
| 0 Skeleton | 2026-11-26 | #1 | FastAPI app factory, probes, OTel + Prometheus, compose profiles, CI (ci, compose-smoke, security) | Full stack incl. Langfuse healthy in 25 s; `/healthz` p50 1.4 ms |
| 1 Retrieval + ingestion | 2026-11-26 | #2, #3 | pgvector + FTS + RRF + rerank, contextual retrieval, SciFact ablation; S3 → RabbitMQ → Celery with DLQ | Filtered recall 0.015 → 0.845; contextual no gain |
| 2 Agent graph | 2026-11-26/27 | #4, #5, #13 | LangGraph loop, Postgres checkpointer, budgets, HITL; compaction, memory + gate, reflection, GenAI spans | async durability lost 8/30; memory did not replicate |
| 3 MCP + A2A | 2026-11-27 | #6, #7, #8 | mcp-rbac-gateway governance, stateless MCP server behind StatelessHttpProxy, signed A2A card, tool retrieval | Gateway +2 ms per call; specs −94% at 163 tools |
| 5 Guardrails | 2026-11-27 | #9, #10, #11 | OIDC auth, PII edges, spotlighting, injected-doc suite; taint, CaMeL-lite, step + trace policy | Haiku ASR 30% → 0% (camel) |
| 4 Gateway | 2026-11-27 | #12, #18 | LiteLLM 1.110.0 hardened, Redis token buckets, tenant cache, SSE; GatewayModel for the agent, Keycloak profile | Exact hit first token 5 ms vs 87 ms |
| 6 Evals + CI gate | 2026-11-27 | #14-#17 | Trajectory metrics, MAST tags, Haiku judge, paired-bootstrap gate, cost cap | Judge kappa 0.827; gate enforced |
| 7 vLLM (human-run) | 2026-11-27/28 | #19, #20, #22, #23 | vLLM serve config (4 arms), streaming bench, runbook; the L40S run | 1,103 tok/s at c=32 |
| 8 AWS burst (human-run) | 2026-11-27/29 | #21, #24, #25, #26, #27 | Terraform EKS + k3s, Helm, Argo CD, KEDA, Chaos Mesh, pgBackRest drill; the live run and its fixes | All drills passed; $0.64 bill |

Phase 4 ran after Phase 5 by your choice (2026-11-27), so the PR numbers are out of phase order. GEPA vs MIPROv2 (P6.5) was cut by your decision the same day.
