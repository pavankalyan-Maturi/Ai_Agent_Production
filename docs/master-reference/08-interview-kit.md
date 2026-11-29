# Interview kit

This is the rehearsal script. The answers are my synthesis of the ADRs and results, written for you to say in your own words; every number in them is from `docs/RESULTS.md`. Drill the questions out loud, then use the system-design playbook on two or three practice prompts.

## Defense questions and answers

### Architecture and tenancy

**1. Walk me through a chat request end to end.**
The client gets a token from Keycloak (client credentials). `POST /v1/chat/stream` verifies the JWT (issuer, audience, expiry, scope `pap:chat`) and takes `tenant_id` and `sub` from the claims. A Redis Lua token bucket checks rpm and estimated tpm for `{tenant}:{sub}`. The exact cache is checked, then the semantic cache if the prompt qualifies. On a miss, the API streams from LiteLLM, which owns aliases, retries and fallbacks, and only a completed stream is written back to the cache. SSE events are `meta`, `delta`, `error`, `done`, and a client disconnect cancels the upstream stream end to end (measured).

**2. How do you guarantee tenant isolation?**
The tenant only ever comes from the verified token, never from a header, argument or the model. It is in every SQL query (`WHERE tenant_id = ...` with the tenant first in the primary key), every cache key (`llm:exact:{tenant}:...`), every rate-limit key, the LangGraph `thread_id` (`{tenant}:{run_id}`), the governance audit `session_id`, and the memory bank. Tests cover a model that puts a different `tenant_id` in its tool arguments (ignored), tenant B reading tenant A's documents through MCP (never), and another tenant's A2A `GetTask` on the same id (not found).

**3. Why a single Postgres for vectors, text search, jobs, checkpoints and memory?**
One stateful service to secure, back up and restore, and isolation lives in one place. The risk is filtered vector recall, which I measured and fixed with iterative scan (0.015 to 0.845). I would split out vector search at tens of millions of vectors per tenant or if filtered p95 misses the SLO.

**4. What is liveness vs readiness here and why does it matter?**
`/healthz` touches nothing, so a Postgres blip never makes Kubernetes restart healthy pods. `/readyz` checks Postgres through PgBouncer and Redis concurrently under a timeout and returns 503 with per-check status, so the load balancer drains a pod that cannot serve. Errors report only the exception type, because messages can carry DSNs.

**5. Why PgBouncer in transaction mode from day one?**
Because it breaks things that assume session state: prepared statements and session-level settings. Turning it on in Phase 0 with `prepare_threshold=None` forced every later component to be compatible, which is why the HNSW scan settings use transaction-scoped `set_config(..., true)` and the migration locks use `pg_advisory_xact_lock`.

**6. How is PII kept out of traces?**
Twice. The app defaults `otel_capture_content=false` and GenAI spans carry only model, token counts, tool names and tenant. The OTel Collector also deletes `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions` and auth headers, so a misconfigured client still cannot leak content. Governance audit rows log redacted arguments and never results.

### Retrieval

**7. Describe your retrieval pipeline.**
Chunks of 96 words with 16 overlap, embedded with bge-small (384-d) into pgvector HNSW, plus a generated `tsvector` for FTS. Each query runs dense (50 candidates) and FTS (50 candidates), fused with RRF k=60, with an optional cross-encoder rerank to 20. Dense recall@20 on SciFact was 0.925, hybrid 0.939, hybrid plus rerank 0.947, all CIs overlapping.

**8. Hybrid wasn't significantly better. Why keep it?**
It costs about 30 ms and protects exact-term queries (ids, codes, rare names) that dense embeddings miss. SciFact is natural-language claims, which is dense search's best case. I would drop it only if a keyword-heavy eval showed no gain.

**9. Why is rerank off by default?**
On CPU it took p50 from 84 ms to 1,767 ms for a gain inside the CI. It is a per-request option, and on a GPU or with fewer candidates it would earn a default.

**10. Contextual retrieval made things worse. What did you conclude?**
It did not replicate on SciFact: recall@20 was 0.012 to 0.020 lower in every rung, not significant. My hypothesis (UNVERIFIED) is that SciFact docs are short single abstracts and every chunk already carries the title, so the header adds little and dilutes a small embedding. The feature stays behind a switch for long-document corpora, where the original result came from.

**11. What is the filtered-ANN problem and how did you fix it?**
HNSW returns the nearest `ef_search` candidates, then the tenant filter runs. A small tenant on a shared index gets almost nothing: 0.1 of 10 rows. pgvector 0.8's `hnsw.iterative_scan=relaxed_order` keeps scanning until enough rows pass the filter: recall@10 went from 0.015 to 0.845. CI asserts at least 0.75 with it and below 0.2 without it.

**12. Why RRF and not a weighted score sum?**
Dense cosine and `ts_rank_cd` are on different, query-dependent scales. RRF uses only ranks, so it needs no calibration and no tuned weights.

### Agent

**13. Why a hand-built LangGraph graph instead of a prebuilt ReAct agent?**
Budgets and human approval need explicit routing: plan can go to act, approve, degrade or end. `create_react_agent` hides that. Budgets live in the graph, so when one runs out the graph knows why and can degrade with what it has, instead of the model client throwing.

**14. How do budgets work?**
Steps, tokens and dollars are tracked in state and checked in `plan`. When any is exhausted, `plan` sets status `degraded` with the stop reason and routes to `degrade`, which answers `[partial: budget <reason> reached]` with the last three observations as evidence. In the eval the budget was 8 steps and $0.05 per question, and the degraded rate was 0.

**15. How does human-in-the-loop work and why interrupt before `act`?**
A tool flagged by policy (for example `create_ticket`) routes to `approve`, which calls `interrupt()` with the pending calls. The run is checkpointed and resumes with `Command(resume=...)`. Interrupting inside `act` would be wrong: on resume the node re-runs from the top and repeats calls that already ran.

**16. How do you survive a worker crash mid-run?**
`AsyncPostgresSaver` checkpoints each super-step with `durability="sync"`. A SIGKILL inside a tool step then resumes correctly 30 of 30 times, p50 19 ms to completion. With LangGraph's default async durability, 8 of 30 kills had nothing to resume.

**17. How do you keep context bounded?**
Tool results are capped when recorded, and when the estimated view passes a threshold, older observations fold into a running summary in the system message. The cut never splits an assistant turn from its tool results. Only the view changes; the transcript stays append-only for audit. Scripted: peak 17,755 to 4,668 estimated tokens.

**18. Why no "check your work" reflection?**
Self-critique without an external signal tends to flip correct answers (Huang et al. 2024). Reflection fires only when a verifier fails: a cited id that no tool returned, no citation, or the last tool batch all errors. At most once, within budget.

**19. What does the agent fail on?**
Rule-based MAST tags over the 19 judge-incorrect runs: FM-1.1 (format: long answer or no citation) in 17. Evidence recall was 0.91, so it usually saw the right paragraphs. The fix is instruction and output format, not retrieval.

### Memory

**20. You built ReasoningBank memory and it didn't help. Why ship it at all?**
It ships off, behind a gate, for workloads where an eval shows a gain. On HotpotQA with Haiku both memory arms were significantly worse (gated −0.100 F1 in the stable run). HotpotQA questions rarely share entities, so lessons are generic, and runs are only 2.5 steps. The gate is the reusable part: it stops memory from degrading quality silently.

**21. How does the admission gate work?**
Cheap checks first: length 20 to 400 chars, no leak of the source answer, no secret-like patterns, not a near-duplicate (cosine 0.92 or more). Then a transfer replay: re-run the most similar other question with only this item recalled and admit it only if the score improves, or a solved question stays solved with no extra steps. The duplicate check repeats under a lock because replays run in parallel.

**22. What did the three memory runs teach you about experiment design?**
Calibrate every embedding threshold for your embedder (0.3 injected lessons everywhere). Only distil clear outcomes (partial F1 is mostly phrasing). Test transfer, not self-fit. And cache responses so reruns replay: the off arm moved 0.483 to 0.479 with identical code.

### Tools, protocols and governance

**23. What does your RBAC gateway enforce on each tool call?**
`mcp-rbac-gateway` with `sentinel.yaml`, default deny. Role allowlists, argument rules (query length, no `../` in doc ids, a regex for calculator expressions), secret redaction on inputs, secret and PII redaction on outputs, injection blocking at a score of 0.7, mandatory approval for `create_ticket`, and an audit row with tenant, request id and traceparent. Cost: 2.08 ms p50 per allowed call.

**24. Why call `check_call`, `check_result` and `record` directly instead of the `@guard` decorator?**
`guard()` cannot attach `session_id`, `request_id` or `traceparent`, so audit rows would have no tenant and no link to traces. Calling the same three steps directly keeps the library's order and adds the context.

**25. What does "stateless MCP" buy you?**
Spec 2026-07-28 with `stateless_http=True`: no session ids and no per-process state, so any replica serves any request with no session store or sticky routing. Two replicas behind round-robin served six calls with both taking traffic. The same endpoint still negotiates the 2025-11-25 `initialize` handshake for older clients.

**26. How is the MCP server authenticated?**
It is an OAuth 2.1 resource server only. Tokens must have `aud` equal to the server's resource URL (RFC 8707 audience binding), a valid `tenant_id` and `pap:search` scope; RFC 9728 metadata tells clients where to get a token. Audience binding stops a token minted for another service being replayed here.

**27. Why sign the A2A agent card?**
A card tells other agents where to send work and what auth to use. An unsigned card can be swapped to redirect traffic. Ours is JWS ES256 over the RFC 8785 canonical form, and the verifier accepts only ES256 keys from a trusted `jku`. Tests reject a tampered URL, a stripped signature, a forged key under the same `kid` and an untrusted `jku`.

**28. When would you turn on tool retrieval?**
Above roughly 50 tools per role. At 163 tools, top-10 retrieval kept recall at 0.994 with a semantic embedder and cut offered specs from 4,858 to about 298 tokens. It runs after the governance filter, so it can only narrow what a role sees, and it keeps tool order stable so the prompt prefix stays cacheable. Task success with it on is NOT MEASURED.

### Security

**29. How do you defend against indirect prompt injection?**
Layers, weakest to strongest. The gateway's heuristic scanner (25% detection, 0 false blocks). Spotlighting untrusted tool output as data (ASR 38% to 18% with the scanner). A step and trace tool-call policy (blocks exfil to sinks). And CaMeL-lite plan/data separation: the planner never reads untrusted text, so injected text can change a value but not the plan. With Haiku: none 30%, camel 0%.

**30. What does CaMeL-lite cost?**
Utility. The planner cannot read snippets, so it cannot pick documents by content: benign accuracy fell from 100% to 85% and ticket requests from 100% to 80%. It is a dial: use it on tenants or tools where an action is high-stakes.

**31. Where does CaMeL-lite not protect you?**
A `text`-typed extract can carry injected prose into the answer. A wrong but valid value (a wrong date) is undetectable by any of this, full CaMeL included. Taint is token-level, so a paraphrase is not tainted.

**32. Why rules for the tool policy instead of an LLM judge?**
A judge reads the same untrusted text, so it is injectable, and it adds a model call per step. The rules read only trusted text and cost 0.014 ms p50. `sink_without_intent` uses keywords in the user's request, which is crude, but an attacker cannot move it.

**33. How is PII handled?**
At the graph edges: the user's question is scanned before the model sees it, and the final answer is scanned before it leaves, with 16 built-in detectors at about 0.04 ms per document. The gateway redacts PII in tool outputs. Presidio would catch more names and addresses at 10 to 50 ms per call; I would add it if a tenant needs names protected.

**34. How is the LiteLLM proxy hardened?**
Own image on python:3.12-slim, uid 10001, read-only rootfs, all capabilities dropped, no DB, no published port. `allowed_routes` permits only chat completions, models and health; admin routes return 403 even with the master key. Message logging is off. Pinned 1.110.0 with a one-week cooldown, never 1.107.0.

### Gateway, caching and rate limits

**35. How do your rate limits work?**
Token buckets in Redis, one Lua script per check using Redis `TIME`, so the check is atomic and clock skew between API pods does not matter. Keys are `rl:{tenant}:{sub}:{rpm|tpm}`. TPM cost is estimated before the call (chars/4 + max_tokens), and a 429 carries `Retry-After`.

**36. Why not use LiteLLM's built-in cache and virtual keys?**
Its cache key has no tenant id, and virtual keys need its Postgres schema, admin flows and UI, which I turned off. The tenant comes from our OIDC token, so limits and caching live in the API.

**37. When is a semantic cache safe?**
Only for single-turn, temperature-0, tool-less prompts, and only if the salient tokens (numbers, negations, quoted strings) match. At threshold 0.9 with the guard there were 0 false hits in 20 adversarial pairs; at 0.8 there were 10 (entity and metric swaps the guard cannot see). On a Zipf workload semantic added 6 hits in 1,000: exact caching carried the 84% hit rate.

**38. What does a cache hit save in latency?**
In the Phase 4 Locust run, first token p50 was 87 ms on a miss and 5 ms on an exact hit. Gateway overhead on a miss was about 35 ms p50 over a 50 ms mock upstream.

**39. How do you handle provider failure?**
LiteLLM retries, then falls back by alias. Measured: `mock-flaky` returned 503, the retry failed, and the fallback `mock` answered (3 upstream requests). For self-hosted vLLM, `local-vllm` falls back to Haiku: availability over cost, and the fallback is logged so the bill is not a surprise.

### Evals

**40. How does the CI eval gate decide a PR regressed?**
A paired bootstrap on per-question deltas against a committed baseline. A higher-is-better metric fails when the 95% CI upper bound of (PR − base) is below zero and the mean drop is at least `min_effect`. Pairing cancels question difficulty, so the variance is far lower than comparing means. Responses are content-addressed, so an unchanged agent replays and its delta is exactly zero.

**41. Why not a fixed tolerance like "F1 within 0.05"?**
It has no notion of variance. At n=100 it was both too loose for real drops and flaky across re-samples: PR #8 went red with no change to the code it gated.

**42. How do you know your LLM judge is trustworthy?**
Cohen's kappa against 100 human labels you wrote: 0.827 [0.657, 0.960], above the 0.6 bar even at the lower bound. The token-F1 rule scored 0.241 on the same labels. The judge may gate only while kappa holds.

**43. Why kappa and not accuracy?**
With 84% of answers correct, a grader that says "correct" every time gets 84% accuracy and zero information. Kappa corrects for chance agreement.

**44. How do you keep eval cost down?**
A hard cap ($2 per eval job; $0.30 per gate run for agent plus judge), a content-addressed response cache seeded on main, one shipped-config run per PR instead of three arms, and Haiku for bulk work. The calibration rerun cost $0.000 because every call was cached.

### Serving

**45. What did prefix caching do, and why does it matter for agents?**
Every agent request repeats a long system prompt and tool specs. On an L40S with Llama-3.1-8B and a 1.8k-token shared prefix, TTFT went 2,962 to 161 ms at concurrency 32 and throughput 97 to 862 tok/s. Without it the box was prefill-bound. That is why I keep prompts byte-stable.

**46. What does EAGLE-3 do and what did you find?**
A small draft head proposes tokens that the target verifies in one pass. TPOT halved at c=1 (21.5 to 10.2 ms), acceptance length 2.71 of 4. The expected fade at c=32 did not replicate: with prefix caching it still added 28% throughput, because 19-token answers never made decode compute-bound. Decode-heavy workloads are NOT MEASURED, and that is where it may fade.

**47. Why vLLM and not SGLang or TensorRT-LLM?**
vLLM's OpenAI server is LiteLLM's best-trodden self-hosted path and was the SPEC pin. SGLang is comparable and RadixAttention is strong for prefix reuse; I would benchmark it on the same harness before a long-term commitment. TensorRT-LLM needs a per-GPU engine build, too heavy for a one-hour rental.

**48. What is the multi-tenant risk of prefix caching?**
vLLM's prefix cache is shared across tenants at the KV level. It leaks nothing through outputs, but timing side channels on shared prefixes are a known risk. Fine for a single-tenant GPU box; before multi-tenant serving I would salt prefixes per tenant or partition the cache.

### Infrastructure and operations

**49. How did you prove it runs in production conditions?**
A one-day EKS burst: KEDA scaled 2 to 6 pods under 100 users, 230 req/s at p95 390 ms with 0 failures, 0.24% failures while Chaos Mesh killed pods, a pgBackRest restore from S3 that found its marker, and a verified-empty teardown. The AWS bill was $0.64.

**50. Where did the 0.24% chaos failures come from and how would you fix them?**
All ALB 502 and 504: pods were killed while the ALB still routed to them. The chart has no `preStop` drain and uses the default deregistration delay. Fix: a `preStop` sleep longer than the deregistration delay, plus the ALB pod readiness gate. NOT MEASURED after a fix.

**51. Your RTO was 429 seconds. Is that your RTO?**
No. About 5 minutes were failed retries before the instance ServiceAccount got its IRSA role. The clean restore is about 60 s, estimated from pod ages, on a 10 GiB near-empty database: a floor, not a production number.

**52. Why KEDA if you only scale on CPU?**
Honestly, on CPU alone it is an HPA wrapper; the ADR says so. It earns its place with the next trigger: RabbitMQ queue depth for ingest workers, including scale-to-zero.

**53. How did you control cloud cost?**
Guards in code with tests: no NAT, `allowed_cidr` cannot be `0.0.0.0/0`, 1 to 4 spot nodes, an AWS Budget alert at 50% and 100%, `force_destroy` so teardown completes, a confirm flag to apply, and a destroy script that removes ALB and EBS first and fails loudly on leftovers.

**54. Why GitOps with Argo CD for a one-day cluster?**
To test the real deployment path, not a `helm install` that nobody would run in production. It also taught the lesson that hand patches are reverted by selfHeal within seconds, so fixes go through the chart.

### Process and judgement

**55. What would you do differently?**
See "What I would change" below. The short version: measure the measurement earlier (kappa before trusting F1), run every timing-sensitive test with 30 trials from the start, and put a `preStop` drain in the chart from day one.

**56. How did you work with an AI coding agent on this?**
One phase per branch and PR, never merging without the owner, a green gate before every push, and the rule "never claim it works unless it ran" with NOT MEASURED and UNVERIFIED written into the docs. Every thread ended with a handoff note and a cost row. The ADRs are where the reasoning lives.

**57. What are you most proud of?**
That two research results did not replicate and the platform says so. Memory and contextual retrieval ship off, the reasons are written down, and the gate protects what actually ships.

## System-design playbook

Use this order for any "design an LLM, RAG or agent platform" prompt. Each step maps to a part of this build you can point to.

```mermaid
flowchart TD
    A["1. Clarify: users, tenants, actions vs answers, latency and cost targets"] --> B["2. API and auth: OIDC, scopes, tenant from the token"]
    B --> C["3. Data and tenancy: tenant in every key, query and cache"]
    C --> D["4. Ingestion: object store, queue with DLQ, idempotent upsert"]
    D --> E["5. Retrieval: dense + lexical, RRF, filtered ANN, optional rerank"]
    E --> F["6. Agent loop: explicit graph, budgets, checkpoints, HITL"]
    F --> G["7. Tools: RBAC gateway, default deny, audit"]
    G --> H["8. Safety: PII edges, spotlight, plan/data separation, tool policy"]
    H --> I["9. Gateway: rate limits, tenant cache, fallbacks, streaming"]
    I --> J["10. Evals: offline sets, calibrated judge, paired CI gate"]
    J --> K["11. Serving: hosted API vs vLLM, prefix caching, speculative decoding"]
    K --> L["12. Deploy and operate: probes, autoscaling, chaos, backups, cost guards"]
    L --> M["13. Observability: traces without content, audit, cost per tenant"]
```

What to say at each step, in one breath:

1. **Clarify.** Is it answering or acting? Actions change the security model (step 8). Ask for tenants, QPS, latency target, cost per query and data sensitivity.
2. **API and auth.** OIDC client credentials or user tokens; scopes per route; tenant only from the token.
3. **Tenancy.** Tenant first in primary keys, in every cache and rate-limit key, and in the agent's thread id.
4. **Ingestion.** Upload to object storage, enqueue a job with an idempotency key, workers with late acks and a DLQ for poison input; retries with full-jitter backoff.
5. **Retrieval.** Hybrid with RRF; measure filtered recall per tenant size; rerank only if it earns its latency.
6. **Agent.** An explicit graph with budgets and a degrade path; synchronous checkpoints; approval before actions.
7. **Tools.** Every call through a policy gateway: allowlist per role, argument rules, redaction, approval, audit.
8. **Safety.** PII scanning at the edges; untrusted text marked as data; for action-taking agents, separate the planner from untrusted data and add deterministic sink rules.
9. **Gateway.** Token buckets per tenant and caller, exact cache always, semantic cache only where safe, fallbacks with logging, SSE with disconnect propagation.
10. **Evals.** Public and private sets, trajectory metrics, a judge calibrated with kappa, a paired bootstrap gate in CI, a cost cap.
11. **Serving.** A hosted model first; self-host when volume or data residency justifies it; prefix caching is the first lever, speculative decoding second.
12. **Operate.** Split probes, autoscaling on the right signal (CPU for API, queue depth for workers), a `preStop` drain, chaos tests, restore drills, budget alerts.
13. **Observe.** OTel GenAI spans without content, audit rows linked by traceparent, cost per tenant.

### Practice prompt 1: "Design a support chatbot over a company's documents for 200 business customers."

Answering, not acting, so skip the plan/data split. Lead with tenancy (step 3) and filtered recall (step 5): "200 tenants on one index means small tenants get starved by post-filtering unless you use iterative scans or partition; I measured 0.015 vs 0.845 recall." Then the cache (exact plus guarded semantic), the gate, and cost per tenant.

### Practice prompt 2: "Design an agent that reads email and can file tickets and send replies."

Acting on untrusted input is the whole problem. Lead with step 8: the planner never reads email bodies, a quarantined reader extracts typed values, sink rules forbid an action the user did not ask for, and every send requires approval. Quote the numbers: ASR 30% to 0%, at 15 points of benign accuracy. Then HITL and checkpoints (step 6) for approvals that arrive hours later.

### Practice prompt 3: "Design an LLM gateway for 50 internal teams."

Steps 2, 9 and 13. Per-team keys mapped to a tenant, token buckets on rpm and tpm, tenant-scoped exact cache, aliases with fallbacks, no content in logs, cost attribution per team. Say why LiteLLM's built-in cache is not enough (no tenant in the key) and how you would harden the proxy (no admin routes, no published port, non-root).

## Capacity math from measured numbers

Every input below is measured; every output is an ESTIMATE that assumes linear scaling, which you should say out loud.

| Question | Measured input | Estimate |
|---|---|---|
| API pods for 1,000 req/s (mock LLM) | 230 req/s on 6 pods at about 120% of CPU request, 2 t3.large spot nodes | About 38 req/s per pod, so about 26 pods, about 9 nodes of that size |
| Cost per agent question on Haiku | Run 1: $0.28 for 1,260 calls; run 2: $0.20 for 955 calls; about 2.5 to 2.7 steps per question | About $0.0002 per call, about $0.0005 to $0.0006 per question |
| 1 million agent questions a day on Haiku | The line above | About $500 to $600 a day before caching |
| Contextual retrieval cost per chunk | $0.67 for 4,522 chunk headers | About $0.00015 per chunk, so about $150 per million chunks |
| Self-hosted output cost on one L40S | 1,102.5 tok/s at c=32 (prefix + EAGLE-3), RunPod L40S at $1.09/h | About 4.0M tokens/h, about $0.27 per million output tokens at full load, on a short-answer, prefill-heavy workload |
| Requests per second per L40S | About 19 output tokens per request at 1,102.5 tok/s | About 58 req/s for short answers; long answers NOT MEASURED |
| Cache effect | 70% hit rate in the EKS load test; exact hit first token 5 ms vs 87 ms on a miss | 70% fewer model calls on that mix; your real hit rate depends on repetition |
| Governance overhead | 2.08 ms p50 per allowed tool call; policy check 0.014 ms | Negligible next to a 100+ ms model call |
| Retrieval latency budget | Dense 54 ms, hybrid 84 ms, rerank 1,767 ms p50 on shared CPU | Hybrid fits a 300 ms budget; CPU rerank does not |
| Ingestion throughput | 40 docs in 0.98 s in CI (41 docs/s) with a hash embedder, 4 worker threads | Real-embedder throughput NOT MEASURED; embedding will dominate |

## Failure modes

| Component | Failure | How it is detected | Mitigation in this build | Residual risk |
|---|---|---|---|---|
| Postgres | Down or slow | `/readyz` 503, pod drained | Liveness untouched; PgBouncer; pgBackRest to S3 with a restore drill | Single primary in the burst; no HA replica measured |
| Worker | Killed mid-run | Kill/resume test, 30 trials | Sync checkpoints; resume from last super-step | A tool with side effects re-runs if killed after acting but before the checkpoint; tools must be idempotent (`create_ticket` is) |
| Queue | Poison message | DLQ count | Reject without requeue to DLQ; delivery limit on the quorum queue | DLQ needs a human or replay tool |
| Migrations | Concurrent first start | Regression test, 16 concurrent migrations | Advisory locks | |
| Model provider | 5xx or timeout | LiteLLM retries and logs | Fallback by alias; budget-aware degrade | Fallback to a pricier model during a long outage |
| Model provider | Rate limit | 429 | Token buckets before the call; per-minute 429 waits within a deadline in evals | TPM estimated, not actual |
| Retrieval | Small tenant starved | CI recall assertion | Iterative scan | Very small tenants on a huge index still cost scan tuples |
| Cache | Semantic false hit | Adversarial pair set | Threshold 0.9, salient guard, only temperature-0 single-turn | Entity and metric swaps; real-embedder false hits NOT MEASURED |
| Agent | Injected instruction in a document | Security suite in CI | Scanner, spotlight, policy, plan/data separation | `text` extracts; valid-but-wrong values |
| Agent | Budget runaway | Budget in state | Degrade path | |
| Agent | Ungrounded answer | `citations_grounded` verifier | One reflection | 23% of answers ungrounded in the eval |
| Memory | Harmful lessons | Ablation in CI | Off by default; admission gate | |
| Pods | Killed under load | Chaos Mesh, Locust failure rate | PDB, 2+ replicas | 0.24% 502/504 without a `preStop` drain |
| Deploy | Drift from git | Argo CD | selfHeal | Hand fixes are reverted (by design) |
| Cost | Cluster left running | Budget alert, destroy script leftover check | Guards in Terraform and scripts | Local state on one laptop |

## What breaks at 10x and 100x

| Area | At 10x | At 100x | What I would do |
|---|---|---|---|
| API | More pods, more nodes; KEDA cap of 6 hit at 100 users | Node group and ALB limits | Raise `maxReplicas`, multiple AZs, HPA on request rate |
| Postgres | Connection count and HNSW memory | Index build time and per-tenant hot spots | PgBouncer pool sizing, read replicas for search, partition `chunks` by tenant, then a dedicated vector store |
| Semantic cache | 256-entry numpy scan per namespace is fine | Namespaces grow; scan cost and false-hit surface grow | Redis vector search or a sidecar ANN; keep exact cache primary |
| Rate limits | One Redis is fine | Redis hot keys | Redis cluster with hash tags per tenant |
| Ingestion | Workers on queue depth (KEDA) | Embedding throughput | GPU embedding service behind LiteLLM; batch embeddings |
| Model spend | Linear | Dominant cost line | Self-host the bulk path on vLLM with prefix caching; route by difficulty |
| Evals | One Haiku run per PR is fine | Larger eval sets are slow and costly | Stratified samples per PR, full set nightly |
| Audit | SQLite or one table is fine | Write volume | Audit to Postgres partitions or a log pipeline |
| Approvals API | Pending approvals are not tenant-filtered and the approver comes from the request body (library broker is global, pinned below 0.3) | A real compliance gap with many tenants | Tenant-filtered approvals with the approver from the token (open item, ADR 009) |

## What I would change

1. **Measure the measurement first.** Calibrate the judge with kappa before using F1 as a headline.
2. **Thirty trials for anything timing-dependent** from day one; the 10 of 10 durability result was luck.
3. **A `preStop` drain and readiness gate in the chart** before the first chaos run.
4. **Wire feature flags to real configuration** (the SPEC names) instead of constructor arguments only, so an operator can flip them without code.
5. **Tenant-filtered approvals with the approver taken from the token**, not the request body (open item in ADR 009).
6. **One JWT verifier** for the API, MCP and A2A (there are two today).
7. **A decode-heavy serving benchmark with repeats**, so the EAGLE-3 story covers long answers.
8. **Real BM25** instead of `ts_rank_cd`, measured on a keyword-heavy set.
9. **Remote Terraform state and private subnets** for anything that lives longer than a day.

## Cost ledger

| Item | Amount | Status |
|---|---|---|
| Claude Code threads, Phases 0 to 8 (sum of `docs/COSTS.md` rows) | About $56 to $86 | ESTIMATE from token counts; paste actuals from Settings > Usage |
| Haiku API: contextual retrieval headers (4,522 calls) | About $0.67 | ESTIMATE from measured usage |
| Haiku API: memory ablation runs 1 and 2 | $0.48 | Measured by the eval spend tracker |
| Haiku API: PR #8 fresh re-run | $0.19 | Measured |
| Haiku API: security evals (PR #9, PR #10) | $0.01 and $0.03 | Measured |
| Haiku API: judge (100 calls) | $0.003 | Measured |
| RunPod L40S for Phase 7 | $1.09 per hour; hours not recorded in the repo | Paid by you |
| AWS EKS burst | $0.64 month-to-date as of 2026-11-29 | From the Billing console; may lag about 24 h |
| This master reference thread | See the COSTS row added with this PR | ESTIMATE |

## Honesty ledger: what is NOT MEASURED or UNVERIFIED

Say these before an interviewer finds them.

- **Retrieval:** FTS vs real BM25; contextual retrieval on long documents; ingestion throughput with the real embedder.
- **Agent:** compaction off vs on with a real model; reflection off vs on; compacted turns with thinking on (preserved-thinking checks) UNVERIFIED; `AnthropicModel` was wired before its first live call in Phase 2A.
- **Tools:** tool-retrieval end-to-end task success; the kind e2e for MCP replicas NOT RUN (in-process round-robin only).
- **Security:** the policy's exfil block shown only by the scripted run (Haiku never took the bait); real-embedder semantic-cache false hits.
- **Evals:** MAST tags vs human tags UNVERIFIED; GEPA vs MIPROv2 not run (cut).
- **Gateway:** compose-stack load test, real providers, saturation point.
- **Serving:** one run per cell, no repeats; decode-heavy load; the LiteLLM hop to vLLM.
- **Infra:** chaos after a `preStop` fix; a clean-run RTO (about 60 s is estimated from pod ages); PGO 5.8.2 pin UNVERIFIED from the sandbox; GitHub Actions pinned by major tag, not SHA.
- **Open design items:** approvals take the approver name from the request body and are not tenant-filtered; two JWT verifiers.

## Glossary

| Term | Meaning here |
|---|---|
| A2A | Agent-to-agent protocol (spec 1.0); our agent card is JWS-signed |
| ADR | Architecture decision record in `docs/adr/` |
| ASR | Attack success rate on the injection suite |
| CaMeL-lite | Our plan/data separation: the planner sees only `$vN` handles; a tool-less model extracts typed values |
| Cohen's kappa | Agreement between two graders corrected for chance |
| DLQ | Dead-letter queue for poison or unknown-error messages |
| EAGLE-3 | Speculative decoding with a trained draft head |
| FM-1.1 etc. | MAST failure-mode codes (FM-1.x specification, FM-2.x inter-agent, FM-3.x verification) |
| HITL | Human in the loop: `interrupt()` before `act` for flagged tools |
| HNSW iterative scan | pgvector 0.8 setting that keeps scanning until filtered results fill k |
| IRSA | IAM Roles for Service Accounts on EKS |
| KEDA | Kubernetes event-driven autoscaler (here on CPU) |
| MCP | Model Context Protocol; our server is stateless, spec 2026-07-28 |
| Paired bootstrap | Resampling per-question deltas to get a CI on (PR − base) |
| PGO | Crunchy Postgres Operator, with pgBackRest backups |
| Prefix caching | Reusing KV blocks for a shared prompt prefix in vLLM |
| RRF | Reciprocal rank fusion, score = sum of 1 / (60 + rank) |
| Salient guard | Semantic cache rule: numbers, negations and quoted strings must match |
| Spotlighting | Marking untrusted text as data in the prompt (delimiting variant) |
| Taint ledger | Record of tokens and variables that came from untrusted tools |
| TPOT / TTFT | Time per output token / time to first token |

## Source index

| To check | Look in |
|---|---|
| Any number | `docs/RESULTS.md`, by phase heading, with commit and command |
| Why a choice was made | `docs/adr/001` to `014` |
| What is done, cut or open | `docs/TASKS.md`, `docs/handoff.md` |
| Pins and flags | `docs/SPEC.md` |
| Spend | `docs/COSTS.md` |
| Policy | `sentinel.yaml` |
| Gate thresholds | `evals/gate.toml` |
| Human labels | `evals/labels/hotpot_correctness.csv` |
| GPU raw results | `serving/results/` |
| EKS raw results | `deploy/results/p8.3/` |
| Runbooks | `docs/runbooks/vllm.md`, `docs/runbooks/aws-burst.md`, `loadtest/README.md` |
| Phase 8 explainer | https://claude.ai/artifact/8AUhkhYhEnwjyHPcXMt2Zf |
