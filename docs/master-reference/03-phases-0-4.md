# Phases 0 to 4

Every phase below uses the same template: goal and acceptance test, what was built, the code that matters, measured results, the decision, and what is still unverified. The research techniques introduced in these phases get their full treatment in the Research lab tab; the incidents in War stories.

## Phase 0: skeleton (PR #1)

**Goal.** A service whose probes, traces and metrics are real from day one, so every later phase attaches numbers to the same pipeline. Acceptance: CI green; compose-smoke boots `obs` + Langfuse, `/api/public/health` OK and spans arrive.

**Built.** `apps/api/main.py` app factory (`uvicorn --factory apps.api.main:create_app`), `apps/api/settings.py` (pydantic-settings, `PAP_*` env), `apps/api/health.py`, `apps/api/telemetry.py`, compose profiles `core | obs | llmobs | full` (later `auth`), Grafana dashboard JSON, CI `ci.yml`, `compose-smoke.yml`, `security.yml` (pip-audit, Trivy image + config), Dockerfile (python:3.12-slim + `apt-get upgrade`, uv venv, non-root, HEALTHCHECK).

**Readiness checks never raise and never leak a DSN** (`apps/api/health.py:54-66`):

```python
async def _run(name: str, check: Check, settings: Settings) -> tuple[str, CheckResult]:
    start = time.perf_counter()
    try:
        await asyncio.wait_for(check(settings), timeout=settings.readiness_timeout_s)
        return name, CheckResult(ok=True, latency_ms=(time.perf_counter() - start) * 1000)
    except Exception as exc:  # report, never raise, from a probe
        return name, CheckResult(
            ok=False,
            latency_ms=(time.perf_counter() - start) * 1000,
            error=type(exc).__name__,  # type only: messages can carry DSNs
        )
```

**PII off in traces, enforced at the collector too** (`deploy/compose/otel/config.yaml:7-16`):

```yaml
processors:
  batch: {}
  memory_limiter: {check_interval: 1s, limit_mib: 256}
  # Defence in depth for rule 8: drop GenAI content attributes even if a client sends them.
  attributes/strip_pii:
    actions:
      - {key: gen_ai.input.messages, action: delete}
      - {key: gen_ai.output.messages, action: delete}
      - {key: gen_ai.system_instructions, action: delete}
      - {key: http.request.header.authorization, action: delete}
```

**Measured.** 11 unit tests; core+obs healthy in 16 s, +Langfuse in 25 s from fresh volumes; `/healthz` p50 1.41 ms, `/readyz` (Postgres via PgBouncer + Redis) p50 10.67 ms, traced `/v1/ping` p50 1.68 ms; pip-audit clean. First CI run then found a HIGH libzstd CVE (fixed by `apt-get upgrade`) and a SeaweedFS bucket-init race (fixed by verify + retry).

**Decisions (ADR 001).** Liveness touches nothing so a Postgres blip never restarts healthy pods; readiness checks dependencies concurrently under a timeout. PgBouncer in transaction mode from day one with `prepare_threshold=None`, because that is the setting that breaks LangGraph later. Prometheus labels by route template (cardinality). SeaweedFS instead of MinIO (images unpullable). A separate Redis for Langfuse (`noeviction`) vs the app's LRU cache.

**Unverified.** GitHub Actions pinned by major tag, not SHA (follow-up).

## Phase 1A: hybrid retrieval (PR #2)

**Goal.** Ingest-ready retrieval with a measured ablation ladder (naive → contextual → +lexical → +rerank) on a BEIR SciFact slice, and a filtered-recall test for tenant filters.

**Built.** `retrieval/chunking.py` (96 words / 16 overlap), `retrieval/embedding.py` (fastembed `BAAI/bge-small-en-v1.5`, 384-d, CPU), `retrieval/store.py`, `retrieval/fusion.py`, `retrieval/rerank.py` (`Xenova/ms-marco-MiniLM-L-6-v2`), `retrieval/contextual.py`, `retrieval/pipeline.py`, `evals/retrieval/` + `eval-retrieval.yml`.

**One table, tenant first** (`retrieval/store.py:22-40`):

```sql
CREATE TABLE IF NOT EXISTS chunks (
    tenant_id  text        NOT NULL,
    chunk_id   text        NOT NULL,
    doc_id     text        NOT NULL,
    ord        int         NOT NULL,
    content    text        NOT NULL,
    context    text        NOT NULL DEFAULT '',
    embedding  vector({dim}) NOT NULL,
    tsv        tsvector GENERATED ALWAYS AS
               (to_tsvector('english', context || ' ' || content)) STORED,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, chunk_id)
);
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv);
```

**Filtered ANN with iterative scan, safe behind PgBouncer** (`retrieval/store.py:108-129`): settings are transaction-local (`set_config(..., true)`), so they never leak to another client's pooled connection.

```python
with self._conn() as conn, conn.transaction():
    conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(ef_search),))
    conn.execute("SELECT set_config('hnsw.iterative_scan', %s, true)", (iterative_scan,))
    conn.execute("SELECT set_config('hnsw.max_scan_tuples', %s, true)", (str(max_scan_tuples),))
    rows = conn.execute(
        """
        SELECT chunk_id, doc_id, content, embedding <=> %s AS dist
        FROM chunks WHERE tenant_id = %s
        ORDER BY embedding <=> %s LIMIT %s
        """,
        (q, tenant_id, q, k),
    ).fetchall()
rows.sort(key=lambda r: r[3])  # relaxed_order can emit slightly out-of-order rows
```

**Lexical side is Postgres FTS, labelled honestly as not BM25** (`retrieval/store.py:131-149`): OR over query lexemes, `ts_rank_cd`.

```sql
WITH q AS (
  SELECT replace(plainto_tsquery('english', %s)::text, '&', '|')::tsquery AS q
)
SELECT chunk_id, doc_id, content, ts_rank_cd(tsv, q.q) AS r
FROM chunks, q
WHERE tenant_id = %s AND tsv @@ q.q
ORDER BY r DESC, chunk_id LIMIT %s
```

**Fusion is rank-only, so dense and FTS scores need no calibration** (`retrieval/fusion.py:8-21`):

```python
def rrf(ranked_lists: list[list[Hit]], k: int = 60, top_k: int | None = None) -> list[Hit]:
    scores: dict[str, float] = {}
    first: dict[str, Hit] = {}
    for hits in ranked_lists:
        for rank, h in enumerate(hits, start=1):
            scores[h.chunk_id] = scores.get(h.chunk_id, 0.0) + 1.0 / (k + rank)
            first.setdefault(h.chunk_id, h)
    order = sorted(scores, key=lambda cid: (-scores[cid], cid))
    out = [Hit(cid, first[cid].doc_id, scores[cid], first[cid].content) for cid in order]
    return out[:top_k] if top_k else out
```

**Contextual retrieval prompt, with the document block prompt-cached** (`retrieval/contextual.py:29-36`, `:109-128`):

```python
DOC_PROMPT = "<document>\n{doc}\n</document>"
CHUNK_PROMPT = (
    "Here is the chunk we want to situate within the whole document\n"
    "<chunk>\n{chunk}\n</chunk>\n"
    "Please give a short succinct context to situate this chunk within the overall document "
    "for the purposes of improving search retrieval of the chunk. "
    "Answer only with the succinct context and nothing else."
)
# ...
resp = self._client.messages.create(
    model=self.model,
    max_tokens=self.max_tokens,
    thinking={"type": "disabled"},
    output_config={"effort": "low"},
    messages=[
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": DOC_PROMPT.format(doc=doc_text),
                    "cache_control": {"type": "ephemeral"},
                },
                {"type": "text", "text": CHUNK_PROMPT.format(chunk=chunk_text)},
            ],
        }
    ],
)
```

Contexts are cached on disk by `sha256(prompt version, model, doc, chunk)`, so each is paid once.

**Measured** (eval-retrieval run 45894089753, 200 queries, 1,500 docs):

| Variant | Retrieval | Recall@20 [95% CI] | nDCG@10 | p50 / p95 ms |
|---|---|---|---|---|
| naive | dense | 0.925 [0.890, 0.958] | 0.796 | 54 / 64 |
| naive | hybrid RRF k=60 | 0.939 [0.906, 0.969] | 0.776 | 84 / 122 |
| naive | hybrid + rerank 50→20 | 0.947 [0.917, 0.974] | 0.808 | 1767 / 2825 |
| contextual | dense | 0.905 | 0.797 | 31 / 45 |
| contextual | hybrid | 0.927 | 0.792 | 81 / 124 |
| contextual | hybrid + rerank | 0.942 | 0.805 | 1729 / 2790 |

Filtered ANN, 20k-row tenant + 200-row tenant, k=10: `iterative_scan=off` recall 0.015 (0.1 of 10 rows returned), `relaxed_order` 0.845 (10 of 10). CI asserts ≥ 0.75 on, < 0.2 off.

**Decision (ADR 002).** pgvector, not a separate vector DB: one fewer stateful service, and tenant isolation stays in SQL. Hybrid stays on (cheap, protects exact-term queries), rerank is per-request (1.3 s p50 on CPU for a gain inside the CI), contextual is an ingest option, off by default. The provider sits behind a `Contextualizer` protocol (Groq free tier or Haiku); Groq's 8,000 TPM ceiling would have needed 7-8 hours of calls, so the run used Haiku for $0.67.

**Unverified.** FTS vs a real BM25 extension (pg_search) not compared; contextual on long multi-section documents NOT MEASURED.

## Phase 1B: ingestion (PR #3)

**Goal.** S3 upload → RabbitMQ → Celery ingest with retries, a DLQ and idempotency. Acceptance: DLQ test on poison docs.

**Built.** `apps/api/ingest.py` (`POST /v1/ingest`), `apps/ingest/jobs.py` (ledger), `apps/ingest/celery_app.py`, `apps/ingest/tasks.py`, `apps/ingest/enqueue.py`, integration tests with moto + RabbitMQ + pgvector.

**Queue topology: quorum queue with a dead-letter exchange and a delivery limit** (`apps/ingest/celery_app.py:24-36`):

```python
def ingest_queue() -> Queue:
    return Queue(
        INGEST_QUEUE,
        Exchange(INGEST_QUEUE, type="direct", durable=True),
        routing_key=INGEST_QUEUE,
        durable=True,
        queue_arguments={
            "x-queue-type": "quorum",
            "x-dead-letter-exchange": DLX,
            "x-dead-letter-routing-key": DLQ,
            "x-delivery-limit": DELIVERY_LIMIT,
        },
    )
```

**Celery settings that make "never silently lost" true** (`apps/ingest/celery_app.py:63-71`):

```python
app.conf.update(
    # ...
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # Anything that escapes the task is rejected (-> DLQ), never acked and silently lost.
    task_acks_on_failure_or_timeout=False,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_backend=None,
    # ...
)
```

**Failure classes in the task** (`apps/ingest/tasks.py:96-130`, trimmed):

```python
@shared_task(bind=True, name="pap.ingest_document", acks_late=True, max_retries=None)
def ingest_document(self, tenant_id, bucket, key, ikey):
    try:
        s, s3, jobs, store, embedder = _deps()
        claimed = jobs.claim(tenant_id, ikey)
    except psycopg.OperationalError as e:  # DB not reachable yet: retry, never drop
        raise self.retry(exc=e, countdown=backoff(self.request.retries), max_retries=10) from e
    if not claimed:
        return {"status": "duplicate", "ikey": ikey}
    try:
        text = fetch_text(s3, bucket, key, s.ingest_max_bytes)
        n = index_documents(store, embedder, [doc])
    except PoisonDocument as e:
        jobs.fail(tenant_id, ikey, f"poison: {e}")
        raise Reject(str(e), requeue=False) from e  # -> dead-letter exchange -> ingest.dlq
    except TRANSIENT as e:
        if self.request.retries >= s.ingest_max_retries:
            jobs.fail(tenant_id, ikey, f"retries exhausted: {type(e).__name__}: {e}")
            raise Reject(f"retries exhausted: {e}", requeue=False) from e
        raise self.retry(exc=e, countdown=backoff(self.request.retries)) from e
    except Exception as e:  # unknown bug: park in the DLQ for inspection, don't hot-loop
        jobs.fail(tenant_id, ikey, f"error: {type(e).__name__}: {e}")
        raise Reject(f"{type(e).__name__}: {e}", requeue=False) from e
    jobs.finish(tenant_id, ikey, n)
```

Backoff is full jitter: `random.uniform(0, min(cap, base * 2**retries))` with cap 60 s (`apps/ingest/tasks.py:38-41`). The idempotency key defaults to `sha256(tenant, bucket, key, etag)[:32]`, so the same object version is ingested once and a re-upload with a new etag is a new job.

**Measured** (CI, fresh DB + broker): 40 docs + 4 poison in 0.98 s (41 docs/s), DLQ 4/4 (binary, empty, oversize, missing), duplicate enqueues suppressed 10/10, transient S3 error ×2 → done on attempt 3, redelivery of a done job → 0 new chunks.

**Decision (ADR 003).** RabbitMQ over Redis-as-broker (per-message dead-lettering and delivery limits), no Celery result backend (Postgres ledger is the source of truth), unknown errors to the DLQ rather than retry (a bug cannot hot-loop). SQS with a redrive policy is the AWS equivalent.

**Open.** A shorter re-ingested doc leaves stale higher-`ord` chunks (delete-by-doc before upsert is the fix); UTF-8 text only; real-embedder throughput NOT MEASURED.

## Phase 2A: agent loop, checkpointing, budgets, HITL (PR #4)

**Goal.** LangGraph planner/executor with search, fetch_doc and calculator; a Postgres checkpointer that survives a worker kill; step/token/USD budgets with graceful degrade; human approval for flagged tools.

**Built.** `agent/state.py`, `agent/graph.py`, `agent/model.py` (`ChatModel.decide(messages, tools) -> Decision`, `ScriptedModel` for CI, `AnthropicModel`), `agent/tools.py`, `agent/runner.py`, `scripts/bench_agent.py`.

**State: the caller owns tenant and role, reducers keep the transcript append-only** (`agent/state.py:12-20`, budgets `:43-56`):

```python
class AgentState(TypedDict, total=False):
    tenant_id: str  # set by the caller from the authenticated request, never by the model
    question: str
    role: str  # RBAC role (sentinel.yaml), set by the caller like tenant_id, never by the model
    approvals: dict[str, str]  # tool_call_id -> approver, filled when a human approves a pause
    messages: Annotated[list[dict[str, Any]], operator.add]
    steps: int
    tokens: int
    usd: float
    # ... compaction, memory, reflection, guardrail and taint fields follow


@dataclass(frozen=True)
class Budget:
    max_steps: int = 8
    max_tokens: int = 50_000
    max_usd: float = 0.25

    def exhausted(self, s: AgentState) -> str | None:
        if s.get("steps", 0) >= self.max_steps:
            return "max_steps"
        if s.get("tokens", 0) >= self.max_tokens:
            return "max_tokens"
        if s.get("usd", 0.0) >= self.max_usd:
            return "max_usd"
        return None
```

**Durable runs** (`agent/runner.py:12-34`): the advisory lock and `durability="sync"` both came from real failures (War stories).

```python
DURABILITY: Literal["sync"] = "sync"


@asynccontextmanager
async def postgres_checkpointer(dsn: str) -> AsyncIterator[AsyncPostgresSaver]:
    async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as lock:
            await lock.execute("SELECT pg_advisory_lock(hashtext('pap.migrate.checkpoints'))")
            try:
                await saver.setup()
            finally:
                await lock.execute("SELECT pg_advisory_unlock(hashtext('pap.migrate.checkpoints'))")
        yield saver


def run_config(tenant_id: str, run_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{tenant_id}:{run_id}"}}
```

**HITL: interrupt first, because the node re-runs from the top on resume** (`agent/graph.py:248-284`, trimmed):

```python
def approve(state: AgentState) -> AgentState:
    # interrupt() must come first: on resume this node re-runs from the top.
    calls = state["messages"][-1]["tool_calls"]
    flagged = [c for c in calls if needs_human(state, c)]
    if not flagged:  # a checkpoint resumed after a policy change; nothing to review
        return {}
    decision = interrupt({"tool_calls": flagged, "role": state.get("role")})
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    if approved:
        return {"approvals": {**state.get("approvals", {}), **{c["id"]: who for c in flagged}}}
    # Rejected: answer every call with a rejection so the transcript stays valid.
    return {
        "messages": [
            {
                "role": "tool",
                "tool_call_id": c["id"],
                "name": c["name"],
                "content": "rejected by human reviewer",
            }
            for c in calls
        ]
    }
```

Resume is `Command(resume={"approved": True, "approver": "alice"})`; the pause is a checkpoint, so approval can come from another process (tested with two savers).

**Degrade without another model call** (`agent/graph.py:429-433`):

```python
def degrade(state: AgentState) -> AgentState:
    obs = [m["content"] for m in state["messages"] if m["role"] == "tool"][-3:]
    partial = "\n".join(o[:300] for o in obs) or "no observations"
    reason = state.get("stop_reason")
    return {"answer": f"[partial: budget {reason} reached] Evidence so far:\n{partial}"}
```

**Calculator is an AST walk**, not `eval`: numbers and `+ - * / ** %` only, exponent ≤ 100, 200 chars.

**Measured** (scripted model, 10 tool steps = 22 super-steps): run p50 19.8 ms in memory vs 67.8 ms with AsyncPostgresSaver (≈2.2 ms per super-step); SIGKILL in a tool step then resume: 10/10 correct (later shown to be luck, see Phase 2B); resume p50 23 ms. Budgets each stop after the 3rd call with a marked partial answer.

**Decision (ADR 004).** Hand-built `StateGraph`, not `create_react_agent` (it hides the routing budgets and approval need). Budget checked in the graph, not the model client, so the graph knows why it stopped and can degrade. USD from usage × list price (Sonnet 5.5 $2/$10 per MTok, Haiku 5.5 $0.10/$0.50), prompt-cache discounts ignored, so the estimate is conservative; a run can overshoot by at most one call.

**Open.** Checkpointer behind PgBouncer transaction pooling UNVERIFIED (tests connect directly); no checkpoint pruning.

## Phase 2B: compaction, memory, reflection, GenAI spans (PR #5, #13)

**Goal.** Context compaction with a token chart, ReasoningBank-style experience memory with an admission gate and a memory off/on/gated ablation on HotpotQA, grounded reflection only on external failure signals.

**Built.** `agent/compaction.py`, `agent/memory.py`, `agent/reflection.py`, `agent/telemetry.py`, `scripts/token_chart.py`, `evals/agent/` + `eval-agent.yml` (response cache, $2 hard cap).

**Compaction keeps the transcript whole and changes only the model's view** (`agent/compaction.py:37-66`):

```python
def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    head = max_chars * 3 // 4
    tail = max_chars - head
    return f"{text[:head]}\n[... {len(text) - max_chars} chars truncated ...]\n{text[-tail:]}"


def view(messages, compacted_upto: int, summary: str) -> list[Message]:
    out = []
    for i, m in enumerate(messages):
        if i == 0 and m["role"] == "system" and summary:
            m = {**m, "content": f"{m['content']}\n\nSummary of earlier findings:\n{summary}"}
        elif i < compacted_upto and m["role"] == "tool":
            m = {**m, "content": STUB}
        elif i < compacted_upto and m["role"] == "assistant":
            m = {k: v for k, v in m.items() if k != "raw"}
        out.append(m)
    return out


def cut_point(messages, keep_last: int) -> int:
    """Index before which messages may be compacted; never splits an assistant/tool group."""
    cut = max(2, len(messages) - keep_last)
    while cut < len(messages) and messages[cut]["role"] == "tool":
        cut += 1
    return cut
```

**Reflection only on external signals** (`agent/reflection.py:33-42`):

```python
def citations_grounded(messages, answer: str) -> str | None:
    """Every [doc_id] cited must have come back from search/fetch_doc in this run."""
    cited = set(_CITE.findall(answer))
    if not cited:
        return "the answer cites no [doc_id]; cite the documents the answer comes from"
    unknown = sorted(cited - seen_doc_ids(messages))
    if unknown:
        return f"cited ids never returned by a tool: {', '.join(unknown[:5])}"
    return None
```

The memory admission gate's code is in the Research lab tab.

**Measured.**
- Durability fix: with LangGraph's default `durability="async"`, 8 of 30 SIGKILL trials had no checkpoint to resume; with `"sync"`, 0 of 30. After the fix: 30/30 correct, run p50 74.7 ms, ≈2.4 ms per super-step.
- Compaction (scripted, 12 × 6 kB results): peak view 17,755 → 4,668 estimated tokens, sum over run 115,739 → 33,979 (−71%), same answer.
- Memory ablation (HotpotQA 100, Haiku 5.5): run 3 on main, reproduced 4 times from cache: off F1 0.501, on 0.421, gated 0.401. Memory ships off. PR #13 made eval-agent gate the shipped config (off ≥ 0.501 − 0.05) and report memory arms only.

**GenAI spans.** `chat {model}` and `execute_tool {name}` with `gen_ai.*` attributes and `pap.tenant_id`, no content. Semconv pinned by package version (0.66b2, schema 1.44.0) because the semconv repo was unreachable from the sandbox (commit UNVERIFIED).

**Unverified.** Compaction off vs on with a real model NOT MEASURED; compacted assistant turns lose raw provider blocks (thinking), so behaviour with thinking on is UNVERIFIED.

## Phase 3A: tool governance with mcp-rbac-gateway (PR #6)

**Goal (your request).** Your library `mcp-rbac-gateway` as the zero-trust layer for every agent tool: role allowlists, argument constraints, secret/PII redaction, injection blocking, approvals and an audit trail.

**Built.** `sentinel.yaml`, `agent/governance.py`, `create_ticket` action tool, `apps/api/security.py` (`/api/v1/security/approvals` + `/audit`), `scripts/bench_governance.py`, `tests/security/test_governance.py`.

**The policy file, default deny** (`sentinel.yaml`, trimmed):

```yaml
version: 1
default_agent: anonymous
default_action: deny
agents:
  anonymous: {deny: ["*"]}
  researcher:
    token_env: PAP_MCP_RESEARCHER_TOKEN
    allow: [search, fetch_doc, calculator]
    arguments:
      search:
        query: {required: true, max_length: 500, deny_pattern: "[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f]"}
      fetch_doc:
        doc_id: {required: true, max_length: 200, deny_pattern: "\\.\\./|^/|[\\x00-\\x1f]"}
      calculator:
        expression: {required: true, pattern: "[0-9+\\-*/%(). eE]{1,200}"}
  operator:
    inherits: [researcher]
    token_env: PAP_MCP_OPERATOR_TOKEN
    allow: [create_ticket]
    require_approval: [create_ticket]
    arguments:
      create_ticket:
        title: {required: true, max_length: 120, deny_pattern: "[\\r\\n]"}
        priority: {allowed_values: [low, medium, high]}
scanner:
  redact_inputs: true
  redact_outputs: true
  scan_inputs_for_injection: true
  strip_invisible: true
  prompt_injection: {enabled: true, action: block, threshold: 0.7}
hitl: {enabled: true, mode: auto_deny, timeout_seconds: 300, destructive_hint: true}
audit: {enabled: true, log_arguments: true, log_results: false, max_payload_chars: 2000}
```

**The library's own pipeline, called step by step so the audit row gets the tenant, call id and trace** (`agent/governance.py:155-208`, trimmed):

```python
verdict = await self.sentinel.check_call(role, name, args)  # policy -> input redaction -> injection -> approval
if not verdict.allowed:
    await self._record(verdict, tenant_id, call_id, latency_ms=ms())
    return denial(name, verdict.decision.value, verdict.reason)
try:
    result = await asyncio.to_thread(tool.fn, tenant_id, verdict.arguments)
except Exception as e:  # a tool failure is an observation, not a crash
    ...
    return f"error: {reason}"
check = self.sentinel.check_result(result)  # output redaction -> injection score
if check.blocked:
    await self._record(verdict, tenant_id, call_id, decision=AuditDecision.BLOCKED_INJECTION, ...)
    return denial(name, AuditDecision.BLOCKED_INJECTION.value, check.reason or "blocked")
await self._record(verdict, tenant_id, call_id, latency_ms=ms(), result=check.payload, result_check=check)
return str(check.payload)
```

**Measured** (local, n=2000): raw tool 3.9 µs; governed allowed p50 2.08 ms / p95 2.63 ms; denied 1.81 ms; output scan of 2 kB 0.94 ms.

**Decision (ADR 006).** Call `check_call`/`check_result`/`record` directly instead of `@guard`, because `guard()` cannot attach `session_id="tenant:<id>"`, `request_id=<tool_call_id>` or `traceparent`. One approval decision with a durable pause: the policy decides whether a call needs a human, the LangGraph interrupt is the pause (survives restarts), and the gateway's `CallbackApprover` records who approved. Denials become `error: tool_denied {...}` observations, not crashes. Differences found by reading the 0.2.0 wheel (import name `mcp_rbac_gateway`, no audit endpoint, no tenant on audit rows) went to the upstream change list `/mnt/project-files/phase3/mcp-rbac-gateway-0.3-prompt.md`.

## Phase 3B: stateless MCP server behind the gateway (PR #7)

**Goal.** MCP spec 2026-07-28 (stateless Streamable HTTP), SDK v2 clients of both eras, replicas with no session store, OAuth per spec, external traffic through your library's proxy.

**Built.** `mcp_server/server.py`, `mcp_server/auth.py`, `mcp_server/gateway.py`, `mcp_server/app.py`, `scripts/bench_mcp.py`, 24 tests.

**Read-only tools, stateless transport, DNS-rebinding protection** (`mcp_server/server.py:26`, `:63-68`):

```python
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


# ...
def build_app(mcp: MCPServer, allowed_hosts: list[str]) -> Starlette:
    app = mcp.streamable_http_app(
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=allowed_hosts),
    )
```

Auth is a resource server only: PyJWT requiring `exp`, `iss`, `sub`, `aud` = this server's resource URL (RFC 8707), a `tenant_id` matching the tenant regex, and scope `pap:search` (else 403). The SDK serves RFC 9728 protected-resource metadata and `WWW-Authenticate: Bearer ... resource_metadata=...`. `AuthSettings.validate_token_resource=True` adds the SDK's own resource check.

**Measured** (in-process, n=1000): direct p50 2.63 ms / p95 3.70 ms; through StatelessHttpProxy 6.07 / 7.85 ms (gateway ≈ +3.4 ms). Tests: `auto` negotiates 2026-07-28, pinned 2026-07-28 works, `legacy` negotiates 2025-11-25; every bad-token case rejected before any tool runs; two replicas behind round-robin served 6 calls with no affinity; header/body mismatch → 400 `-32020`; tenant A never sees tenant B (Postgres integration).

**Decision (ADR 007).** Pin moved `mcp[cli]==2.0.*` → `2.3.*` because pip-audit flagged five CVEs in 2.0.1 (fixed in 2.2.0). The gateway is the single enforcement point; the server is never exposed. Rejected: a stateful session store (the spec's stateless mode removes it), tenant in a header or argument (forgeable).

**Limits.** StatelessHttpProxy speaks only 2026-07-28 (2025-era clients go direct); gateway audit rows have no tenant (library writes `session_id=None`, upstream ask); callers send two credentials (OAuth token for tenant, `X-Sentinel-Token` for role); kind e2e NOT RUN.

## Phase 3C: A2A card and tool retrieval (PR #8)

**Goal.** A2A 1.0 agent card at `/.well-known/agent-card.json` with `supported_interfaces`, skills and `security_requirements`, JWS-signed and verified by a test client; RAG-MCP tool retrieval behind a flag with a tool-count scaling eval.

**Built.** `agent_a2a/card.py`, `agent_a2a/server.py` (package is `agent_a2a`, because a top-level `a2a/` shadows the SDK import), `agent/tool_retrieval.py`, `evals/tools/` + `eval-tools.yml`.

**Signing and pinned verification** (`agent_a2a/card.py:88-108`):

```python
def sign_card(card: AgentCard, key: ec.EllipticCurvePrivateKey, kid: str, jku: str) -> AgentCard:
    header: ProtectedHeader = {"kid": kid, "alg": ALG, "jku": jku, "typ": "JOSE"}
    return create_agent_card_signer(key, header)(card)


def verifier_from_jwks(keyset: dict[str, Any], *, trusted_jku: str) -> Callable[[AgentCard], None]:
    """Client side: accept only keys from the JWKS we fetched from a jku we trust."""
    keys = {k["kid"]: jwt.PyJWK(k) for k in keyset.get("keys", [])}

    def provider(kid: str | None, jku: str | None) -> jwt.PyJWK:
        if jku != trusted_jku or kid not in keys:
            raise jwt.InvalidKeyError(f"untrusted key kid={kid!r} jku={jku!r}")
        return keys[kid]

    return create_signature_verifier(provider, [ALG])  # ES256 only: no algorithm confusion
```

**Tool selection that never widens access and keeps the prompt prefix stable** (`agent/tool_retrieval.py:39-49`):

```python
def select(
    self, question: str, specs: Sequence[ToolSpec], used: Iterable[str] = ()
) -> list[ToolSpec]:
    if len(specs) <= self.k:
        return list(specs)
    self.index(specs)
    q = np.asarray(self.embedder.embed_query(question))
    ranked = sorted(specs, key=lambda s: -float(q @ self._index[s.name]))
    keep = {s.name for s in ranked[: self.k]} | set(used) | set(self.always)
    return [s for s in specs if s.name in keep]  # stable order: keeps prompts cacheable
```

Selection runs after the governance filter, so an always-include of `create_ticket` stays invisible to a researcher (tested).

**Measured.** A2A: 10 tests (tampered interface URL → `InvalidSignaturesError`, missing signature, forged key under the same kid, untrusted jku all rejected; JWKS has no `d`; SendMessage end to end with the governance audit showing `researcher / search / allowed`; another tenant's `GetTask` → not found; MCP-audience token → 401). Tool retrieval at 163 tools: specs 4,858 → ≈295 tokens at k=10; bge-small recall@5 0.963, recall@10 0.994; selection ≈7 ms on CPU.

**Decision (ADR 008).** Card served with ETag and `max-age=300`; trust bootstrap is out of band (the client must already know which `jku` to trust), the same limit as any JWKS scheme; `x5c` chain or key pinning is the stronger option (NOT DONE). Tool retrieval default off: with 3-4 tools it returns them unchanged.

**Limits.** A2A task store is the SDK's in-memory one (lost on restart, not shared across replicas); end-to-end task success with tool retrieval and a real model NOT MEASURED.

## Phase 4: LLM gateway (PR #12, #18)

**Goal.** One choke point for provider keys, retries and fallbacks, hardened LiteLLM with its CVE list, per-key rate limits, exact + semantic cache with a false-hit test, SSE with disconnect propagation, a Locust run.

**Built.** `gateway/litellm.yaml`, `deploy/litellm/Dockerfile` (uid 10001, read-only rootfs, `cap_drop: ALL`, no DB, no published port), `gateway/ratelimit.py`, `gateway/cache.py`, `gateway/cache_pairs.py` (false-hit set), `gateway/client.py`, `gateway/mock_llm.py`, `apps/api/chat.py`, `loadtest/locustfile.py`; follow-ups `gateway/agent_model.py` (`GatewayModel`) and the Keycloak `auth` profile with `scripts/keycloak_smoke.sh`.

**LiteLLM config: aliases, fallbacks, and a route allowlist** (`gateway/litellm.yaml`, trimmed):

```yaml
model_list:
  - model_name: agent-default
    litellm_params: {model: anthropic/claude-sonnet-5-5, api_key: os.environ/ANTHROPIC_API_KEY}
  - model_name: agent-fast
    litellm_params: {model: anthropic/claude-haiku-5-5, api_key: os.environ/ANTHROPIC_API_KEY}
  - model_name: local-vllm
    litellm_params: {model: hosted_vllm/local-llm, api_base: os.environ/VLLM_API_BASE,
                     api_key: os.environ/VLLM_API_KEY}
router_settings:
  num_retries: 1
  timeout: 60
  fallbacks:
    - agent-default: [agent-fast]
    - local-vllm: [agent-fast]  # GPU box down -> paid Haiku; drop this line to fail closed
litellm_settings:
  drop_params: true
  turn_off_message_logging: true  # no prompts/completions in proxy logs or callbacks (PII)
  cache: false                    # our cache is tenant-scoped
general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
  disable_spend_logs: true
  allowed_routes: ["/chat/completions", "/v1/chat/completions", "/health/liveliness",
                   "/health/readiness", "/v1/models", "/models"]
```

**Token bucket: one atomic Lua script on Redis server time** (`gateway/ratelimit.py:16-33`):

```lua
local cap = tonumber(ARGV[1]); local rate = tonumber(ARGV[2]); local cost = tonumber(ARGV[3])
local t = redis.call('TIME'); local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local s = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(s[1]) or cap; local ts = tonumber(s[2]) or now
tokens = math.min(cap, tokens + (now - ts) * rate / 1000)
local allowed = 0; local wait = 0
if cost > cap then
  wait = -1
elseif tokens >= cost then
  tokens = tokens - cost; allowed = 1
else
  wait = math.ceil((cost - tokens) * 1000 / rate)
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], math.ceil(cap * 1000 / rate) + 1000)
return {allowed, wait, math.floor(tokens)}
```

Keys are `rl:{tenant}:{sub}:{rpm|tpm}`; TPM cost is estimated before the call (chars/4 + `max_tokens`); 429 carries `Retry-After` (3600 when the cost can never fit).

**Cache: tenant in every key, semantic only where it is safe** (`gateway/cache.py:48-117`, trimmed):

```python
def salient(text: str) -> tuple[str, ...]:
    t = text.lower()
    toks = set(_NUM.findall(t)) | {a or b for a, b in _QUOTED.findall(t)}
    toks |= {w for w in re.findall(r"[a-z']+", t) if w in _NEG}
    return tuple(sorted(toks))


def semantic_query(messages, params) -> str | None:
    """The user prompt if the request is semantically cacheable, else None."""
    if params.get("temperature") not in (None, 0, 0.0) or params.get("tools"):
        return None
    users = [m for m in messages if m.get("role") == "user"]
    others = [m for m in messages if m.get("role") not in ("user", "system")]
    if len(users) != 1 or others or not isinstance(users[0].get("content"), str):
        return None
    return str(users[0]["content"])


def exact_key(self, tenant, model, messages, params) -> str:
    return f"{self.prefix}:exact:{tenant}:{_sha([model, list(messages), params])}"


def semantic_ns(self, tenant, model, messages, params) -> str:
    system = [m.get("content") for m in messages if m.get("role") == "system"]
    return f"{self.prefix}:sem:{tenant}:{_sha([model, system, params])}"


# get(): exact first; then up to 256 vectors per namespace scanned with numpy;
# a semantic hit needs score >= threshold AND identical salient tokens
for i in np.argsort(-scores):
    if scores[i] < self.threshold:
        break
    if not self.guard or rows[i]["s"] == sal:
        r = rows[i]
        return Hit("semantic", r["text"], r["in"], r["out"], float(scores[i]))
```

**SSE with honest cancellation** (`apps/api/chat.py:121-149`, trimmed):

```python
async def events() -> AsyncIterator[str]:
    if hit is not None:
        yield _sse("meta", {"cache": hit.kind, "model": model})
        yield _sse("delta", {"text": hit.text})
        yield _sse("done", {})
        return
    yield _sse("meta", {"cache": "miss", "model": model})
    parts: list[str] = []
    try:
        async for delta in deps.upstream.stream(model, messages, body.max_tokens):
            parts.append(delta)
            yield _sse("delta", {"text": delta})
    except httpx.HTTPError as e:
        yield _sse("error", {"error": "upstream unavailable"})
        return
    except BaseException:  # client disconnect -> CancelledError; upstream closed on unwind
        STREAMS.labels("cancelled").inc()
        raise
    await deps.cache.put(who.tenant_id, model, messages, params, "".join(parts), 0, len(parts))
    yield _sse("done", {})
```

**Measured** (cloud sandbox, mock upstream with 50 ms latency):
- LiteLLM: `mock-flaky` 503 → fallback answered (3 upstream requests: 1 + retry + fallback); admin routes `/key/generate`, `/config/update`, `/user/new`, `/model/new` → 403; `/docs` 404; cancelling a stream after 0.5 s → upstream recorded 1 cancelled stream.
- Locust 2.47.0, 60 s, 50 users: first token on a miss p50 87 / p95 190 ms; full stream on a miss p50 110 ms; first token on an exact hit p50 5 / p95 9 ms; 0 failures, 46 req/s (user-bound), 67% hit rate; gateway overhead ≈ 35 ms p50 over the mock.
- Cache false hits on 35 templated pairs: threshold 0.9 guard on → 10/15 paraphrase hits, 0/20 false hits; guard off → 5 false hits (all negation); 0.8 guard on → 10/20 false hits (entity and metric swaps). Zipf 1,000 requests: 84.4% hit rate, 838 exact vs 6 semantic.

**Decision (ADR 011).** LiteLLM 1.110.0, not the 2-day-old 1.111.0: a one-week cooldown on a package with a supply-chain incident in its history; 1.107.0 banned. Caching and limits live in the API because LiteLLM's cache key has no tenant and virtual keys need its Postgres schema and admin UI. RedisVL rejected (needs Redis Stack; a numpy scan of ≤256 entries is ≈1.6 ms). `GatewayModel` wraps any `ChatModel` with the same buckets and a tenant-scoped exact cache of the whole `Decision`; evals stay unwrapped so eval spend accounting is unchanged.

**Unverified.** Compose-stack Locust, real providers, saturation point and real-embedder false hits NOT MEASURED; the static `/ui` bundle is still served (its API calls 403, no published port).
