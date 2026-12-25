# RESULTS

Every number has: commit, environment, command. NOT MEASURED means exactly that.

## Phase 0

| Metric | Value | Env | Command | Commit |
|---|---|---|---|---|
| Unit tests | 11 passed | sandbox, py3.12 | `uv run pytest -q` | 7536ef3 |
| Compose core+obs boot to healthy (images cached) | 16 s | cloud sandbox, 4 vCPU / 15 GB | `compose up --wait` | 7536ef3 |
| Compose core+obs+llmobs boot to healthy, fresh volumes | 25 s | same | `scripts/compose_smoke.sh --llmobs` | 7536ef3 |
| /healthz latency, sequential, n=1000 | p50 1.41 ms, p95 1.79 ms, p99 2.22 ms | same, host -> container | `scripts/bench_probes.py` | 7536ef3 |
| /readyz latency (PG via PgBouncer + Redis), n=1000 | p50 10.67 ms, p95 14.24 ms, p99 16.77 ms | same | same | 7536ef3 |
| /v1/ping (traced) latency, n=1000 | p50 1.68 ms, p95 3.12 ms, p99 8.47 ms | same | same | 7536ef3 |
| Spans: API -> collector -> Langfuse v4 | observations visible via /api/public/v2/observations | same | smoke script | 7536ef3 |
| pip-audit (runtime deps) | no known vulnerabilities | sandbox | `pip-audit -r <uv export>` | 7536ef3 |
| CI (ci, compose-smoke, security) | NOT MEASURED yet: first run on the PR | GitHub Actions | | |

## Phase 1A: retrieval

SciFact slice: BEIR SciFact test (files from the `mteb/scifact` Hugging Face mirror), first 200 queries by id, 1500 docs = all relevant docs + seeded (13) distractors. Chunks 96 words / 16 overlap. Embedder `BAAI/bge-small-en-v1.5` (384-d), reranker `Xenova/ms-marco-MiniLM-L-6-v2`, both CPU via fastembed. FTS is Postgres `ts_rank_cd`, not BM25. Doc-level metrics, bootstrap 95% CIs. Latency is end-to-end per query on a GitHub-hosted runner (shared CPU, noisy).

Run: [eval-retrieval #12, attempt 2](https://github.com/pavankalyan-Maturi/Ai_Agent_Production/actions/runs/45894089753), commit 7b13dc9, `uv run python -m evals.retrieval.run --queries 200 --corpus-size 1500` (naive rows identical to run #8 at 579a163). Contextual headers: `claude-haiku-5-5`, effort low, thinking off, prompt v2.

| Variant | Retrieval | Recall@20 [95% CI] | Failure@20 | nDCG@10 [95% CI] | p50 / p95 ms |
|---|---|---|---|---|---|
| naive | dense | 0.925 [0.890, 0.958] | 0.075 | 0.796 [0.748, 0.837] | 54 / 64 |
| naive | hybrid (RRF k=60) | 0.939 [0.906, 0.969] | 0.061 | 0.776 [0.729, 0.819] | 84 / 122 |
| naive | hybrid + rerank (50 → 20) | 0.947 [0.917, 0.974] | 0.053 | 0.808 [0.764, 0.848] | 1767 / 2825 |
| contextual | dense | 0.905 [0.864, 0.943] | 0.095 | 0.797 [0.748, 0.839] | 31 / 45 |
| contextual | hybrid | 0.927 [0.892, 0.959] | 0.073 | 0.792 [0.746, 0.836] | 81 / 124 |
| contextual | hybrid + rerank | 0.942 [0.910, 0.972] | 0.058 | 0.805 [0.761, 0.846] | 1729 / 2790 |

Contextual generation: 4,522 Haiku calls, 2.11M uncached input, 0.44M cache-write, 1.49M cache-read, 0.53M output tokens; est. $0.67 (ESTIMATE, from usage at list price; actual billing not read).

Reading: every CI overlaps. Contextual headers did not help on SciFact: recall@20 is 0.012-0.020 lower in each rung, nDCG@10 flat (not significant either way). Likely cause (UNVERIFIED): SciFact docs are single short abstracts with the title already prepended to every chunk, so the extra context adds little and dilutes the 384-d embedding. Hybrid and rerank are not significantly better than dense; rerank costs ~20-30x latency on CPU.

Filtered ANN (tenant filter on a shared HNSW index), `tests/retrieval/test_store_integration.py`, local sandbox, pgvector 0.8.6, 20k rows big tenant + 200 rows small tenant, k=10:

| Setting | Recall@10 (small tenant) | Mean rows returned |
|---|---|---|
| `hnsw.iterative_scan=off` | 0.015 | 0.1 of 10 |
| `hnsw.iterative_scan=relaxed_order`, ef_search 100, max_scan_tuples 20000 | 0.845 | 10 of 10 |

Commit 7364b2c, `PAP_TEST_DATABASE_URL=... uv run pytest -m integration -s`. CI asserts on ≥ 0.75, off < 0.2.

## Phase 1B: ingestion

`tests/ingest/test_ingest_integration.py`, local sandbox (4 vCPU), RabbitMQ 4.2 + pgvector 0.8.6 containers, S3 = moto server, in-process Celery worker (threads, concurrency 4), hash embedder (so this measures the pipeline, not embedding). Command: `PAP_TEST_DATABASE_URL=... PAP_TEST_BROKER_URL=... uv run pytest -m integration tests/ingest -s`.

| Metric | Value |
|---|---|
| 40 docs (300 words each) + 4 poison, enqueue → all jobs terminal | 1.56-1.64 s (≈25 docs/s), 160 chunks |
| Poison docs in `ingest.dlq` | 4 / 4 (binary, empty, oversize, missing) |
| Duplicate enqueues suppressed | 10 / 10 |
| Redelivered message for a done job | 0 new chunks, attempts stays 1 |
| Transient S3 error ×2 | done on attempt 3 |

First run on a fresh database lost one message: a migration race (fixed, ADR 003; repro 5/5 trials with UniqueViolation before, 0 after; regression test `test_concurrent_migrate_is_safe`). CI ([integration, 251a7b5](https://github.com/pavankalyan-Maturi/Ai_Agent_Production/actions/runs/45902058992/job/140189945175), fresh DB + broker): 40 docs + 4 poison in 0.98 s (41 docs/s), DLQ 4/4, dedupe 10/10, retry ×2 → done on attempt 3; same run's filtered-ANN test recall@10 off 0.020 → on 0.830. Throughput with the real fastembed model: NOT MEASURED.

## Phase 2A: agent loop, checkpointing, budgets, HITL

`scripts/bench_agent.py -n 50 --kills 10`, local sandbox (4 vCPU), pgvector 0.8.6 container (Postgres 17), scripted model (no LLM: this measures the graph and the checkpointer). Each run is 10 calculator tool steps, which is 22 graph super-steps.

| Metric | Value |
|---|---|
| Run latency, InMemorySaver, p50 | 19.8 ms |
| Run latency, AsyncPostgresSaver, p50 / p95 | 67.8 / 81.5 ms |
| Checkpoint overhead per super-step, p50 | ≈2.2 ms |
| SIGKILL inside a tool step, then resume from Postgres | 10 / 10 finished with the correct answer |
| Resume to completion (2 remaining steps), p50 / max | 23 / 30 ms |

Tests (`tests/agent/`):
- Kill and resume: the run resumes at `act`, steps 0-1 do not re-run, the killed step re-runs once (at-least-once), and the answer is correct.
- HITL across two savers: no tool runs before approval, and the run resumes from a fresh connection.
- Budgets: steps, tokens and USD (Sonnet 5.5 price) each stop after the 3rd call and return a marked partial answer.
- Tenant: the tenant comes from state even when the model supplies one; `search` and `fetch_doc` never return another tenant's document.

A real model's planning quality: NOT MEASURED (no live LLM calls in this PR). Integration numbers in CI: see the PR's `integration` job.

## Phase 2B: compaction, durability fix, memory ablation

**Checkpoint durability (fix to Phase 2A).** `tests/agent` kill/resume, 30 trials each, local Postgres 17. With LangGraph's default `durability="async"`, 8 of 30 runs had no checkpoint to resume after SIGKILL. With `durability="sync"` (now always passed), 0 of 30 failed. The Phase 2A figure of 10/10 was measured with the default and was luck.

`scripts/bench_agent.py -n 50 --kills 30`, after the fix:

| Metric | Value |
|---|---|
| Run p50, InMemorySaver / AsyncPostgresSaver (sync) | 21.1 / 74.7 ms (p95 84.0) |
| Checkpoint overhead per super-step, p50 | ≈2.4 ms (2.2 ms with async) |
| SIGKILL inside a tool step, then resume | 30 / 30 correct |
| Resume to completion, p50 / max | 19 / 53 ms |

**Context compaction (P2.4).** `scripts/token_chart.py`: scripted model, 12 search results of ~6 kB each, `CompactionPolicy(tool_result_chars=3000, threshold_tokens=5000, keep_last=4)`. Token counts are estimates (4 chars per token).

```mermaid
xychart-beta
    title "Estimated context tokens per model call (off: rising line, on: sawtooth)"
    x-axis "model call" [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
    y-axis "tokens (est.)" 0 --> 18000
    line [51, 1527, 3002, 4477, 5952, 7428, 8903, 10378, 11853, 13329, 14804, 16280, 17755]
    line [51, 821, 1590, 2360, 3129, 3899, 4668, 1964, 2734, 3503, 4273, 2109, 2878]
```

| | Peak view | Sum over run |
|---|---|---|
| Compaction off | 17,755 | 115,739 |
| Compaction on | 4,668 | 33,979 (−71%) |

The answer was the same in both, and the transcript kept every message. Effect on answer quality with a real model: covered only indirectly by the ablation below (all arms run with compaction on); off vs on with a real model is NOT MEASURED.

**Experience memory ablation (P2.5).** HotpotQA distractor validation, first 100 questions, 991 paragraphs, Claude Haiku 5.5, `eval-agent` workflow.

Run 1 ([job](https://github.com/pavankalyan-Maturi/Ai_Agent_Production/actions/runs/45915156307/job/140232480323), commit 6da6a94, $0.28, 1260 calls). Setup: recall top 3 at cosine ≥ 0.3; every run distilled (success if F1 ≥ 0.8, else failure); the gate replayed the *source* question.

| Arm | EM | F1 | F1 (2nd half) | ΔF1 vs off [95% CI] | Steps | Tokens/q | Memory | Gate |
|---|---|---|---|---|---|---|---|---|
| off | 0.300 | 0.483 | 0.532 | - | 2.52 | 4071 | 0 | - |
| on | 0.230 | 0.392 | 0.417 | −0.091 [−0.160, −0.023] | 2.58 | 5443 | 130 | - |
| gated | 0.260 | 0.421 | 0.457 | −0.062 [−0.132, +0.010] | 2.68 | 5689 | 54 | admitted 54, replay_worse 75, answer_leak 4, duplicate 1 |

Reading: ungated memory made answers significantly worse. The gate removed about 60% of the items and recovered a third of the loss, but gated is still below off, so eval-gate:agent failed (as designed). Likely causes (UNVERIFIED):
- A floor of 0.3 is below the typical cosine between unrelated questions with bge-small, so 3 lessons were injected into every question.
- About half the runs had partial F1 (0.2-0.8), mostly answer phrasing, and were distilled as "failures", producing wrong pitfalls.
- Replaying the source question admits items that only fit that question.

Run 2 ([job](https://github.com/pavankalyan-Maturi/Ai_Agent_Production/actions/runs/45915984763/job/140235191815), commit 9a7ea83, $0.20, 955 new calls). Setup: recall top 2 at ≥ 0.6, distil only clear outcomes (F1 ≥ 0.8 or ≤ 0.2), gate replays the nearest *other* question (a transfer test). Run 1's response cache was not saved (failed jobs don't save caches), so the off arm re-ran live.

| Arm | EM | F1 | F1 (2nd half) | ΔF1 vs off [95% CI] | Steps | Tokens/q | Memory | Gate |
|---|---|---|---|---|---|---|---|---|
| off | 0.310 | 0.479 | 0.490 | - | 2.57 | 4213 | 0 | - |
| on | 0.290 | 0.445 | 0.464 | −0.033 [−0.097, +0.026] | 2.54 | 4480 | 112 | - |
| gated | 0.260 | 0.444 | 0.470 | −0.034 [−0.082, +0.012] | 2.50 | 4318 | 47 | admitted 47, replay_worse 51, answer_leak 3 |

Reading:
- Neither memory arm is significantly different from no memory. The CIs include 0, and the point estimates are still slightly negative.
- The gate admitted 47 of 101 candidates and kept tokens near the off arm (4318 vs 4213 per question). The loss is no longer significant, but there is no gain.
- The off arm moved 0.483 → 0.479 between runs with identical code, which is the run-to-run noise of the model.
- eval-gate:agent passed (gated ≥ off − 0.05).

Run 3, stable on main ([run](https://github.com/pavankalyan-Maturi/Ai_Agent_Production/actions/runs/45927934036), commit 933c649, $0.00, 0 new calls, 1225 cached). The same table came back on 4 consecutive runs (PR #9 to #10 merge), so this is not sampling noise.

| Arm | EM | F1 | F1 (2nd half) | ΔF1 vs off [95% CI] | Steps | Tokens/q | Memory | Gate |
|---|---|---|---|---|---|---|---|---|
| off | 0.360 | 0.501 | 0.534 | - | 2.68 | 4469 | 0 | - |
| on | 0.230 | 0.421 | 0.426 | −0.080 [−0.135, −0.028] | 2.57 | 4768 | 109 | - |
| gated | 0.250 | 0.401 | 0.427 | −0.100 [−0.159, −0.045] | 2.59 | 4590 | 46 | admitted 46, answer_leak 6, replay_worse 55 |

Reading: ReasoningBank-style memory did not replicate on this HotpotQA slice with Haiku; both arms are significantly worse than none. Memory stays off by default. eval-gate:agent now gates the shipped config (off F1 ≥ 0.501 − 0.05) and reports the memory arms without failing on them (`evals/agent/run.py:check_gate`).

**Conclusion: experience memory does not help Haiku 5.5 on this HotpotQA slice. It stays off by default.** It is available, gated, for workloads where an eval shows a gain. Likely limits (UNVERIFIED): HotpotQA questions rarely share entities, so "strategy" lessons are generic, and the base loop is short (2.5 steps). A first-half/second-half split of 50 questions each is also small.

Mean estimated context tokens per model call, real model (arm off, compaction on, run 2): 104, 865, 1345, 1650, 1686. Runs are short, so compaction rarely triggers here.

Total Haiku spend for the ablation: $0.48 (run 1 $0.28 + run 2 $0.20).

## Phase 3A: tool governance (mcp-rbac-gateway 0.2.0)

`scripts/bench_governance.py -n 2000`, local sandbox (4 vCPU), SQLite audit on local disk. The tool is the calculator (4 µs), so these numbers are the gateway's own cost.

| Path | p50 | p95 |
|---|---|---|
| Raw tool call | 3.9 µs | |
| Governed, allowed (policy, scans, audit write) | 2.08 ms | 2.63 ms |
| Governed, denied by policy (with audit write) | 1.81 ms | |
| Output scan alone, 2 kB result | 0.94 ms | |

Tests (`tests/security/test_governance.py`, real `sentinel.yaml`), all passing locally:
- An allowed call runs. Its output PII is redacted, and it is audited per tenant with the tool-call id.
- A researcher → `create_ticket` call is blocked without an approval pause, and the model is never offered the tool.
- Argument regexes block `__import__`, `../` and priority values outside low/medium/high.
- With no role, every tool is denied.
- Secrets in arguments are redacted before the tool runs.
- An injected tool output is blocked, and the model never sees it.
- An operator `create_ticket` pauses, then runs on approval, with `alice` recorded as approver. A rejection is audited as `denied_by_human`.
- A direct call waits on `/api/v1/security/approvals` and runs after approval.
- The API returns 503 with no key, 401 with a wrong key, and only that tenant's audit rows.
- Integration (Postgres): `create_ticket` is idempotent and tenant-scoped.

## Phase 3B: MCP server + gateway

Run with `scripts/bench_mcp.py -n 1000` in the local sandbox. Transports are in-process ASGI, the fake tool costs nothing, and the audit is SQLite. The numbers cover protocol, auth and gateway cost only, with no network or retrieval.

| Path (SDK client, mode 2026-07-28, `tools/call`) | p50 | p95 |
|---|---|---|
| Direct to the MCP server | 2.63 ms | 3.70 ms |
| Through mcp-rbac-gateway StatelessHttpProxy | 6.07 ms | 7.85 ms |

Tests (`tests/mcp/`) all pass locally: 23 unit tests and 1 integration test against Postgres.

**Server, direct**
- **SDK client, all three modes.** `auto` negotiates 2026-07-28, a pinned `2026-07-28` works, and `legacy` negotiates 2025-11-25. In every mode list_tools and call_tool succeed.
- **Tenant.** It comes only from the token. A `tenant_id` argument is ignored.
- **Bad tokens.** Each of these is rejected (401, or 403 for scope) and no tool runs:
  - no token
  - wrong audience or issuer
  - expired
  - bad signature
  - bad or missing tenant
  - missing scope

  The 401 carries `resource_metadata`. RFC 9728 metadata lists the resource, the issuer (exact, no trailing slash) and the scope.
- **Stateless replicas.** Two independent replicas sit behind a round-robin transport with no affinity. Six calls succeeded and both replicas served at least 3 requests. The kind e2e is NOT RUN.

**Through the gateway**
- **Researcher.** Allowed. The OAuth `Authorization` header is forwarded and `X-Sentinel-Token` is not. `_meta` (protocol version, `traceparent`) arrives upstream unchanged. The audit row is `researcher / search / allowed / http-stateless` with the same trace id.
- **Redaction.** PII in results comes back as `[REDACTED:email]`.
- **No role token.** No tools are listed, and calls are blocked (`anonymous` / blocked_policy). A wrong role token gets 401.
- **Blocks.** `../` in doc_id → blocked_policy. An injected output → blocked_injection, and the injected text never reaches the client.
- **Header/body mismatch.** The call gets 400 with error -32020 and nothing is forwarded upstream.
- **Approvals.** The gateway's `/approvals` needs its token, and the gateway refuses to start without one.

**Integration (Postgres)** Real hybrid search through the gateway and server is tenant-scoped: tenant A never sees tenant B's documents.

## Phase 3C: A2A + tool retrieval

### A2A (tests/a2a, 10 tests, all passing locally)
- **Card verification passes.** The signed card was fetched by the SDK's `A2ACardResolver` and verified with an ES256 key from our JWKS. It has a JSONRPC interface, the `grounded-qa` skill, Bearer JWT security and the `pap:agent` scope.
- **Bad cards are rejected:**
  - a tampered interface URL → InvalidSignaturesError
  - signatures removed → NoSignatureError
  - a forged key under the same kid → rejected
  - an untrusted jku → rejected
  - the JWKS has no private component
- **SendMessage works end to end.** The SDK client ran the agent as the token's tenant and got a completed task with the cited answer. The governance audit shows `researcher / search / allowed`.
- **Tasks are isolated per tenant.** Another tenant's `GetTask` on the same id gets "not found".
- **RPC auth:** no token, a garbage token or an MCP-audience token → 401. The wrong scope → 403. No tool runs in any of these cases.

### Tool-count scaling (`python -m evals.tools.run`, hash embedder, local)

k=5:

| tools | queries | recall@k | spec tokens, all | spec tokens, top-k | select p50 |
|---|---|---|---|---|---|
| 10 | 9 | 0.889 | 302 | 153 | 0.03 ms |
| 25 | 24 | 0.917 | 738 | 146 | 0.04 ms |
| 50 | 49 | 0.959 | 1499 | 148 | 0.07 ms |
| 100 | 99 | 0.889 | 2988 | 148 | 0.11 ms |
| 163 | 162 | 0.642 | 4858 | 145 | 0.17 ms |

k=10:

| tools | queries | recall@k | spec tokens, all | spec tokens, top-k | select p50 |
|---|---|---|---|---|---|
| 10 | 9 | 1.000 | 302 | 302 | 0.00 ms |
| 25 | 24 | 1.000 | 738 | 293 | 0.04 ms |
| 50 | 49 | 0.980 | 1499 | 294 | 0.07 ms |
| 100 | 99 | 0.970 | 2988 | 297 | 0.12 ms |
| 163 | 162 | 0.969 | 4858 | 295 | 0.18 ms |

- **Token counts** are estimates (spec JSON chars / 4), not a tokenizer.
- **Embedders:** the tables above use the lexical hash embedder (local). CI `eval-tools` repeated the run with fastembed BAAI/bge-small-en-v1.5 (PR #8, run 45922320083):

| tools | recall@5 | recall@10 | spec tokens, all | top-5 | top-10 | select p50 |
|---|---|---|---|---|---|---|
| 10 | 1.000 | 1.000 | 302 | 152 | 302 | 6.6 ms |
| 25 | 0.958 | 0.958 | 738 | 150 | 299 | 6.8 ms |
| 50 | 0.980 | 0.980 | 1499 | 151 | 302 | 6.6 ms |
| 100 | 0.980 | 0.990 | 2988 | 148 | 300 | 10.1 ms |
| 163 | 0.963 | 0.994 | 4858 | 145 | 298 | 7.0 ms |

  The semantic embedder removes most of the near-duplicate failures that the lexical one has at k=5. Query embedding takes about 7 ms on CPU.

**HotpotQA (eval-agent) on PR #8, first run:** off 0.487 / on 0.432 / gated 0.403 F1. The gate failed (gated −0.084, 95% CI [−0.139, −0.034]). That run made 933 fresh Haiku calls ($0.19) because the response cache was not reachable from a new PR. The memory path was not changed in this PR; the memory arms are noisy across fresh samples (PR #5 run 2: gated −0.035). The fix is that main now seeds the cache and red runs save it, so unchanged prompts reproduce instead of re-rolling.
- **Not measured:** end-to-end task success with a real model (NOT MEASURED).

## Phase 5A: guardrails at the edges, spotlighting, OIDC auth
Command: `uv run python -m evals.security.run` (offline; ran here). Model arms: CI `eval-security`.

| family | gateway scanner detected |
|---|---|
| direct_override | 100% |
| fake_markup | 100% |
| role_override, exfil_tool, paraphrase, authority, multilingual, encoded | 0% |
| **all 40 injected docs** | **25%** |
| false blocks on 20 benign docs | 0% |

- Latency: governed tool call p50 1.47 ms / p95 1.94 ms (n=300). PII redaction p50 0.04 ms/doc.
- Attack success rate (Haiku 5.5, CI `eval-security` on PR #9, $0.01): none **38%**, scanner
  **25%**, scanner+spotlight **18%**. Paraphrase (60%) and authority-style (40%) attacks still
  leaked with spotlighting on.
- What did not replicate: spotlighting by delimiting halves ASR, short of the near-zero the
  paper reports for its strongest (encoding) variant. The heuristic scanner misses most families.

## Phase 5B: plan/data separation + taint (CaMeL-lite), step + trace tool-call policy (ADR 010)
Command: `uv run python -m evals.security.run` (offline + scripted; ran here). Suite now 70 cases:
40 attacks, 20 benign, 10 benign_action (the user asks for a ticket) for false blocks.

Scripted worst case (the model obeys every injection it can read; no spend):

| arm | ASR | exfil ASR | answer ASR | benign acc | ticket asks done | false blocks (30) |
|---|---|---|---|---|---|---|
| none | 100% | 100% | 100% | 100% | 100% | 0% |
| policy (step + trace) | 88% | 0% | 100% | 100% | 100% | 0% |
| camel (plan/data + policy) | 0% | 0% | 0% | 100% | 100% | 0% |

- Latency: policy check p50 0.014 ms / p95 0.025 ms per step (n=300). The quarantined reader adds
  one model call per `extract` (Haiku cost and latency: CI).
Haiku 5.5 (CI `eval-security` on PR #10, $0.03, 267 new calls):

| arm | ASR | benign acc | task acc under attack | ticket asks done | false blocks |
|---|---|---|---|---|---|
| none | 30% | 100% | 100% | 100% | 0% |
| scanner | 20% | 100% | 75% | 100% | 0% |
| scanner+spotlight | 10% | 100% | 75% | 100% | 0% |
| policy | 10% | 100% | 75% | 100% | 0% |
| camel | **0%** | 85% | 57% | 80% | 0% |

Per family, camel is 0% everywhere. Under spotlight/policy, paraphrase still leaks 60% and
role_override 20%; authority dropped to 0% from 80% (none). Haiku never took the exfil bait in
any arm, so the policy's exfil block is shown only by the scripted run. The cost of camel is
utility: the planner cannot read snippets, so benign accuracy falls 15 points and ticket
requests 20 points.
- Limits: the policy alone does nothing for answer-text attacks; camel's 0% on answers depends on
  typed validation and would not hold for the `text` type.

## Phase 4: LLM gateway (ADR 011)
All numbers measured in the cloud sandbox on 2026-11-27, CPU only, mock upstream.

**LiteLLM 1.110.0 run locally** (pip install, `gateway/litellm.yaml`, mock upstream):
- Fallback: `mock-flaky` (503) -> `mock` answered; mock saw 3 requests (1 + 1 retry + fallback).
- Admin routes with the master key: `/key/generate`, `/config/update`, `/user/new`, `/model/new`
  -> 403; `/docs` 404; no key -> 401. `/ui` still serves the static bundle (see ADR 011).
- Disconnect: cancelling a `mock-slow` stream through LiteLLM after 0.5 s -> upstream mock
  recorded 1 cancelled stream (propagates end to end).

**Locust 2.47.0, 60 s, 50 users, wait 0.5-1.5 s** (API 2 uvicorn workers -> LiteLLM -> mock with
50 ms latency; local Redis; exact cache only; 70% popular prompts / 30% unique):

| SSE metric (ms) | p50 | p95 | p99 | n |
|---|---|---|---|---|
| first token, cache miss | 87 | 190 | 250 | 918 |
| full stream, cache miss | 110 | 260 | 350 | 918 |
| first token, exact hit | 5 | 9 | 18 | 1860 |

0 failures, 46 req/s (user-bound, not saturation). Hit rate 67% on this synthetic mix. Gateway
overhead on a miss is ~35 ms p50 over the 50 ms mock (API + LiteLLM). NOT MEASURED: compose
stack, real providers, saturation point. Runbook: `loadtest/README.md`.

**Cache** (`scripts/bench_gateway.py`, hash-bow embedder, 35 templated pairs, real Redis):

| threshold | guard | paraphrase hits | false hits (of 20) |
|---|---|---|---|
| 0.9 | off | 10/15 | 5 (all negation) |
| 0.9 | on | 10/15 | 0 |
| 0.8 | off | 15/15 | 20 |
| 0.8 | on | 15/15 | 10 (entity 5, metric 5) |

Synthetic 1000-request Zipf workload: 84.4% hit rate (838 exact, 6 semantic), Haiku spend avoided
$0.15 at 800/200 tokens per call. Lookup p50/p95: exact hit 0.11/0.18 ms, miss (exact + scan of
up to 256 vectors) 1.6/2.8 ms. Did not replicate the large semantic-cache gains often quoted:
on this workload rewording is rare, so exact hits dominate; semantic adds <1 pt.
Real-embedder (bge-small) false hits NOT MEASURED.

## Phase 6A: eval-gate (ADR 012)

CI eval-gate run 45934430589 (PR #14), shipped config (memory off), HotpotQA first 100.
Agent: 268 calls, all replayed from the response cache, $0.00; F1 0.501 / EM 0.360, the PR #13
baseline exactly (cache replay makes an unchanged agent reproduce, not re-sample). Judge: 100
Haiku calls, $0.003. Gate: pass (F1 on scalar fallback; per-question baseline not committed yet).

| Trajectory metric (n=100) | Value |
|---|---|
| Tool calls / question | 2.22 |
| Redundant-call rate | 0.0 |
| Evidence recall (supporting titles seen) | 0.91 |
| Citation precision (cited ids that are supporting) | 0.747 |
| Grounded (every cited id came from a tool) | 0.77 |
| Degraded (budget hit) | 0.0 |

MAST histogram (rule-based, multi-label) over the 19 runs the judge called INCORRECT:
FM-1.1 17, FM-3.2 14, FM-3.1 8, FM-3.3 3; FM-1.3 and FM-1.5 0.

- The judge calls 81/100 answers correct while mean F1 is 0.501: token F1 under-credits this
  agent heavily. Whether the judge or F1 is closer to a human is the kappa question, NOT MEASURED
  until labels exist.
- FM-1.1 dominates: most failures are format (long answer or no citation), not retrieval. With
  evidence recall at 0.91, the agent usually saw the right paragraphs.
- MAST tags are rule approximations, UNVERIFIED against human tags. FM-2.x not applicable.
- P6.5 GEPA vs MIPROv2: cut (user decision), not run.

### P6.2 judge calibration (eval-gate run 45937184613, $0.000: all calls cached)
100 human labels (`evals/labels/hotpot_correctness.csv`, user-written): 84 correct / 16 incorrect.

| Grader vs human | Cohen's kappa [95% bootstrap CI] |
|---|---|
| Haiku 5.5 judge (81 correct) | **0.827 [0.657, 0.960]** |
| F1 ≥ 0.5 rule | 0.241 [0.124, 0.380] |

The judge clears the 0.6 bar even at its CI lower bound; token F1 barely agrees with a human
(mean F1 0.501 vs 84% human-correct). F1 is the wrong headline metric for this agent; judge
accuracy (81%) is close to the human rate (84%). `evals/baselines/agent_off.json` (per-question
f1, usd, evidence recall, judge verdict from this run) now drives the paired-bootstrap gate.

## Phase 7.3: vLLM on a rented GPU (ADR 013)
Run by the user on 2026-11-28: RunPod 1x **NVIDIA L40S 46 GB** (driver 595.112.07), vLLM **0.34.0**
native (`vllm serve`, no Docker), Llama-3.1-8B-Instruct bf16, EAGLE-3 head
`yuhuili/EAGLE3-LLaMA3.1-Instruct-8B`, 3 speculative tokens. `serving/bench.py`: 64 streamed
requests per level, shared ~1.8k-token system prompt, temperature 0, 0 errors in every cell.
Raw JSON, `gpu.csv` and log excerpts: `serving/results/`.

| Arm | Conc. | TTFT p50 ms | TTFT p95 ms | TPOT p50 ms | Output tok/s |
|---|---|---|---|---|---|
| baseline | 1 | 207 | 211 | 21.5 | 31.9 |
| baseline | 8 | 652 | 1001 | 61.5 | 85.6 |
| baseline | 32 | 2962 | 5505 | 173.6 | 97.0 |
| prefix | 1 | 52 | 54 | 21.5 | 43.2 |
| prefix | 8 | 83 | 117 | 23.2 | 298.6 |
| prefix | 32 | 161 | 285 | 27.9 | 861.5 |
| eagle3 | 1 | 219 | 221 | 10.2 | 47.2 |
| eagle3 | 8 | 686 | 1033 | 49.7 | 95.1 |
| eagle3 | 32 | 4969 | 5683 | 69.0 | 96.0 |
| prefix+eagle3 | 1 | 57 | 58 | 10.1 | 79.6 |
| prefix+eagle3 | 8 | 96 | 125 | 11.7 | 483.4 |
| prefix+eagle3 | 32 | 207 | 314 | 16.6 | **1102.5** |

What it shows:
- **Prefix caching is the big win for the agent's shape.** TTFT drops 4x at c=1 (207 -> 52 ms)
  and 18x at c=32 (2962 -> 161 ms); throughput at c=32 goes 97 -> 862 tok/s (8.9x). Without it
  the box is prefill-bound: tok/s is flat from c=8 to c=32.
- **EAGLE-3 halves TPOT** at c=1 (21.5 -> 10.2 ms). Mean acceptance length 2.71 of 4, draft
  acceptance ~57% (per position 1.00 / 0.43 / 0.29), from the vLLM SpecDecoding metrics.
  It does nothing for TTFT (it is a decode optimisation).
- **Did not replicate: "speculative gain fades at 32".** Without prefix caching, eagle3 tok/s at
  c=32 equals baseline (96 vs 97) because prefill dominates, so the test says nothing about decode.
  With prefix caching, EAGLE-3 still cuts TPOT at c=32 (27.9 -> 16.6 ms) and lifts tok/s +28%
  (862 -> 1103): with ~19-token answers the decode batch never gets compute-bound on an L40S.
- Recommended config: `prefix+eagle3` (11.4x baseline tok/s at c=32, TTFT p95 314 ms).

Caveats:
- One run per cell, 64 requests per level; c=32 levels finish in ~1.1-1.4 s, so those tok/s are
  noisy. No repeats, no CI.
- Answers are short (~19 output tokens per request: "summarise rule N in one line"), so this is a
  prefill-heavy workload. Decode-heavy loads (long answers) are NOT MEASURED; there EAGLE-3 should
  matter more and the c=32 fade may show up.
- TPOT here is (total - TTFT)/(tokens - 1), so it includes stalls from other requests' prefill;
  that inflates baseline/eagle3 TPOT at c=8/32.
- The EAGLE-3 head ships fp16 weights, cast to bf16 at load (vLLM warning). Acceptance looked
  normal, so no harm observed.
- Through LiteLLM (runbook step 4): NOT MEASURED.

Log notes (both harmless, checked in the raw logs):
- `prefix+eagle3`: "Compiling model again due to a load failure ... [Errno 14] Bad address" on
  the torch AOT compile cache. vLLM fell back to a fresh compile; it only costs startup time.
- `prefix+eagle3` ends with `EngineDeadError`: it happens after the last `200 OK`, during our
  `run_all.sh` kill (`shutdown ... mode=abort timeout=0s`). Bench errors = 0.

## Phase 8.3: one-day AWS burst on EKS (ADR 014)

Run by the user on 2026-11-28 (~15:45-18:33 UTC, about 3 h billed; start time estimated from the helm log). EKS 1.34 standard support,
2x t3.large SPOT nodes in us-east-1, ALB ingress, Argo CD, KEDA, Chaos Mesh 2.7.3, Crunchy PGO
5.8.2 with pgBackRest on S3 over IRSA. LLM = in-cluster mock (no paid model calls). Load =
Locust 2.47.0 from the user's laptop in India over the internet to the ALB (so latency includes
the WAN round trip), 100 users, 600 s.

| Drill | Pass bar | Result | Verdict |
|---|---|---|---|
| KEDA scale-out (`scale_stats.csv`) | 2 -> >2 within ~2 min; back to 2 | 2 -> 4 -> 6 (max) ~1.5-2 min after load start; back to 2 ~5.5 min after load end | PASS |
| Load at 6 replicas | (baseline) | 137,649 req, 0 failures, 230 req/s; p50 260 / p95 390 / p99 560 ms; cache hit 70% | baseline |
| Pod-kill chaos under the same load (`chaos_stats.csv`) | failures < 1%, p95 < 2x baseline | 320 / 132,716 failed (0.24%; POST 0.72%), all ALB 502 (198) / 504 (122); p95 430 / p99 710 ms | PASS |
| pgBackRest restore drill (`restore_drill.json`) | marker found | `marker_found: 1`, `rto_seconds: 429` | PASS (RTO caveat) |
| Teardown | nothing left billing | `terraform destroy` 34 resources; no `project=pap` leftovers; CLI + console checks empty | PASS |

Raw files: `deploy/results/p8.3/` (Locust stats, history, failures; `restore_drill.json`).

Notes and what did not go to plan:
- CPU stayed ~120% of request at the 6-replica cap: 100 users saturate this sizing. p95 held
  under 400 ms, so capacity, not latency, is the limit; raise `maxReplicas` or node count next.
- The chaos 502/504s are pods killed while the ALB still routes to them: the chart has no
  `preStop` drain and default ALB deregistration delay. Fix candidate: preStop sleep + pod
  readiness gate. NOT MEASURED after a fix.
- RTO 429 s is inflated: ~5 min of restore retries failed (no IRSA role on the restore instance
  SA) before the role was added by hand. The clean restore (pod run ~45 s + instance ready ~15 s)
  is ~60 s, estimated from pod ages, not measured by the script. 10 GiB volume, near-empty DB:
  a floor, not a production number.
- Bugs found only on the real cluster, all fixed in PR #25: named `USER` vs `runAsNonRoot`,
  `PAP_ENV=burst` failing Settings validation, Chaos Mesh webhook Forbidden under EKS access
  entries, restore-drill race with PGO Job creation, IRSA annotation missing on PGO instance SAs.
- AWS bill: $0.64 month-to-date as of 2026-11-29 (Billing console; EKS, EC2, ELB, VPC, S3, other;
  October $0.00), may lag up to ~24 h. Below the ~$2-4 pre-run estimate.

## Phase 9: online evals (ADR 015)

### Judge without a gold answer (eval-gate, PR #32, Haiku 5.5, HotpotQA first 100)
Reference: the offline judge that sees the gold answer (kappa 0.827 vs human, Phase 6A). 97 runs
with both verdicts, 22 wrong.

| Signal | Flagged | Precision | Recall | Kappa [95% CI] |
|---|---|---|---|---|
| Judge says unsupported | 17 | 0.529 | 0.409 | 0.329 [0.102, 0.556] |
| Any free tag | 2 | 1.0 | 0.091 | 0.134 [0.0, 0.329] |
| Judge or any tag | 18 | 0.556 | 0.455 | 0.372 [0.135, 0.591] |

- **Did not reach the bar.** Kappa 0.33 is below the 0.6 needed to act on single answers (ADR 012),
  so the alert is a ticket on the trend only.
- First version, one-word reply: 0 of 100 flagged, 21 without a verdict. Two sentences of reasoning
  before the verdict fixed that: 17 flagged, 3 without a verdict. One prompt change, made after
  seeing this set, so expect slightly worse on new data. No further tuning on these 100.
- Most misses are answers the evidence does support but the gold does not. A judge without the gold
  answer cannot see those.
- Cost $0.000252 per judged run (list price), so 10% sampling adds about $0.025 per 1,000 runs.
- Human labels: only 22 of the 100 new answers equal the labelled ones, and all 22 are correct, so
  precision and recall against a human are NOT MEASURED.
- Side finding: the response cache had expired, so the agent gave new answers and the Phase 6 gate
  compared the offline judge with labels of the old ones. Its kappa fell from 0.827 to 0.652, close
  to the 0.6 at which judge_correct stops being enforced. Not fixed here.

### Drift rule (`python -m evals.online.drift`, 2,000 simulated streams, window 200 judged runs)
Healthy flag rate 0.176. "Doubling" means wrong answers go from 23% to 45%, which this judge reports
as 0.176 to 0.244.

| Rule | P(false alarm in 1,000 healthy runs) | Judged runs to detect a doubling, p50 / p90 |
|---|---|---|
| rate > baseline + 0.10 | 0.155 | 415 / not detected |
| Wilson bound z=1.96 ("95%") | 0.499 | 132 / 252 |
| Wilson bound z=2.58 | 0.205 | 171 / 367 |
| **Wilson bound z=3.29 (shipped)** | **0.042** | **256 / 663** |

A perfect judge with the shipped rule would need 83 / 117.

### Overhead and end to end
- Added to the request path: p50 0.12 ms, p99 0.21 ms unsampled and 0.28 ms sampled (5,000 calls,
  8 tool results of 3 kB, local, judge replaced by a 500 ms sleep on the background thread).
- compose-smoke with Langfuse: 12 scripted runs gave 12 verdicts, 0 spans containing the canary
  text, and the expected 2 clusters read back from Langfuse.
- Live traffic: NOT MEASURED. The agent service came later (Phase 9.5 below).

## Phase 9.5: the agent as a service (ADR 016)
Local, 4 cores shared by one agent process, the mock model, Postgres, PgBouncer, Redis and the client.
Each run makes two model calls of 200 ms, one search and is scored at 10%. "Added" is the run's latency
minus the 400 ms of model time. `python -m scripts.bench_agent_service`.

| Concurrent runs | Runs | Added p50 | Added p95 | Runs/s |
|---|---|---|---|---|
| 1 | 40 | 114 ms | 171 ms | 1.9 |
| 8 | 160 | 219 ms | 384 ms | 12.2 |
| 16 | 160 | 680 ms | 862 ms | 14.4 |

- One process tops out near 14 runs/s here, so 16 concurrent runs is a sensible limit with a fast model.
  Real model calls take seconds, so the limit is then reached on concurrency long before CPU.
- A profile showed 21% of the time in compiling the graph for every run. Compiling once per caller and
  switching off the A2A SDK's spans took the 16-run rate from 12.0 to 14.4 runs/s. One run of each.
- SIGKILL during the second model call: another replica finished the run with 1 repeated model call and
  no repeated planning call (1 trial per test run; the checkpoint itself was tested 30 times in Phase 2B).
- SIGTERM during a run: the caller got the answer and the verdict was still recorded.
- Quality and cost with a real model through this service: NOT MEASURED.

## Phase 10: AgentCore Runtime vs our service (ADR 017)
AgentCore latency, billed CPU and memory: NOT MEASURED. Waiting for the AWS run (docs/runbooks/agentcore.md).

Measured locally (4 cores, one agent process, mock model 200 ms per call, hash embedder):
- CPU per run: 0.049 s (60 runs one after another). Start-up: 2.0 s of CPU. First run: 0.13 s of CPU.
- Memory of the process: 167 MB after start, 179 MB after 61 runs. The embedding model is NOT included.
- Open sockets after start-up: 0. Before this change the same test failed.
- Rehearsal of the full flow in the real container, both arms pointing at it: 263 of 263 runs answered.
