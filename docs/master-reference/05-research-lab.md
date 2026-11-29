# Research lab

Every research idea in the platform was built behind a switch, measured against a baseline, and kept or turned off on the numbers. This tab is the lab notebook. Each card has the same seven parts: the idea from the paper, how we built it, the switch, the experiment, baseline vs result, whether it replicated and why, and what to run next.

A note on switches: `docs/SPEC.md` names each feature flag (for example `MEMORY_EXPERIENCE=off`). In code they are constructor arguments that are off unless passed, such as `build_graph(recall=..., tool_selector=..., guardrails=...)` and `pipeline(contextualizer=...)`. There is no environment-variable parser that reads the SPEC names. That is a fair thing to say in an interview: the flags are real switches, wired at construction time.

A note on paper numbers: the "paper says" lines summarise each paper's headline claim as published. Check the paper itself before quoting a figure from it in an interview. Our numbers all come from `docs/RESULTS.md` or a named CI run.

## Scoreboard

| Technique | Paper or source | What the paper claims | Our result | Replicated? |
|---|---|---|---|---|
| Contextual retrieval | Anthropic, "Contextual Retrieval" (2024) | Chunk headers cut top-20 retrieval failures by about a third, more with BM25 and rerank | Failure@20 got worse in every rung (dense 0.075 to 0.095) | No |
| Hybrid search + RRF | Cormack et al. 2009 (RRF) | Fusing rankers beats each one | Recall@20 0.925 to 0.939, CIs overlap | Not significant |
| Cross-encoder rerank | MS MARCO MiniLM cross-encoder | Rerank lifts precision at the top | nDCG@10 0.796 to 0.808, CIs overlap, 20-30x latency on CPU | Not significant |
| Filtered ANN, iterative scan | pgvector 0.8 release | Iterative scan fixes recall under selective filters | Small-tenant recall@10 0.015 to 0.845 | Yes, strongly |
| Context compaction | Common agent practice | Bounded context per call | Peak view 17,755 to 4,668 est. tokens, run sum −71% (scripted) | Yes (scripted only) |
| Experience memory | ReasoningBank, Ouyang et al. 2025 | Distilled strategies and pitfalls improve later tasks | Run 3: on −0.080 F1, gated −0.100 F1, both significant | No |
| Memory admission gate | Our design (replay with/without) | n/a | Cut items about 60% and kept tokens flat; no gain | Partly (limits damage) |
| Grounded reflection | Huang et al. 2024, "LLMs cannot self-correct reasoning yet" | Self-critique without external feedback flips correct answers | Built on external signals only; on vs off NOT MEASURED | Not tested |
| Tool retrieval | RAG-MCP, Gan et al. 2025 | Retrieving tools cuts prompt tokens by over half and raises tool-selection accuracy | Offered specs −94% at 163 tools, recall@10 0.994 (fastembed) | Yes on tokens and recall; task success NOT MEASURED |
| Spotlighting | Hines et al. 2024 | Marking untrusted text cuts attack success sharply | ASR 38% to 18% (with scanner) | Partly (halves, not near zero) |
| Plan/data separation | CaMeL, Debenedetti et al. 2025 | Separating control from data blocks injections by design, at some utility cost | ASR 30% to 0%, benign accuracy 100% to 85% | Yes, with the utility cost |
| Step + trace tool policy | Our rules (ADR 010) | n/a | Exfil ASR 100% to 0% (scripted), 0.014 ms per check | Yes for exfil; does nothing for answer text |
| Semantic cache + salient guard | GPTCache-style caching | Large savings from reworded repeats | Semantic added 6 of 1000 hits on a Zipf mix | No (exact hits dominate) |
| Prefix caching | vLLM automatic prefix caching | Reusing a shared prefix cuts prefill | TTFT 18x lower and tok/s 8.9x at c=32 | Yes, strongly |
| EAGLE-3 speculative decoding | Li et al. 2025 | Large single-stream decode speedups; gains shrink at high batch | TPOT halved at c=1; still +28% tok/s at c=32 with prefix caching | Yes at c=1; "fades at 32" did not replicate |
| LLM judge with kappa | Standard calibration practice | A judge is only usable once it agrees with humans | Haiku judge kappa 0.827, token F1 0.241 | Yes |
| MAST failure tags | Cemri et al. 2025 (14 failure modes, 3 groups) | Taxonomy for why multi-agent systems fail | FM-1.1 dominates (17 of 19 failures) | Rule-based approximation, UNVERIFIED |
| GEPA vs MIPROv2 | Agrawal et al. 2025; Opsahl-Ong et al. 2024 | Reflective prompt evolution beats other optimisers | Cut by your decision on 2026-11-27 | Not run |

## How the experiments were run

```mermaid
flowchart LR
    A["Pick a claim from a paper"] --> B["Build it behind a switch, off by default"]
    B --> C["Fixed public slice: SciFact 200 q, HotpotQA 100 q, 70 injection cases"]
    C --> D["Run baseline and treatment as arms of one job"]
    D --> E["Paired bootstrap 95% CI per question"]
    E --> F{"CI excludes zero?"}
    F -- "yes, better" --> G["Keep, make default"]
    F -- "no or worse" --> H["Keep code, switch stays off, write why"]
    G --> I["RESULTS.md row with run link, commit, cost"]
    H --> I
```

The habits that made the numbers trustworthy:

- **Public data, fixed slices.** SciFact first 200 queries by id, HotpotQA distractor validation first 100 questions in dataset order, an in-repo suite of 70 injection cases. Anyone can re-run them.
- **Arms in one job.** Off, on and gated run in the same workflow on the same questions, so a paired test is possible.
- **Paired bootstrap CIs, not point estimates.** A result counts only if the 95% CI on the per-question difference excludes zero.
- **Response cache by content.** Model responses are cached in the Actions cache by a hash of the request. An unchanged agent replays instead of re-sampling, which made Run 3 come back identical on 4 consecutive runs and cost $0.00. Without it, the off arm drifted 0.483 to 0.479 F1 between runs with identical code: that is the model's run-to-run noise.
- **Hard spend caps.** $2 per eval job on new API spend, and every run records its cost.
- **NOT MEASURED is a valid result.** Fork PRs without the secret report NOT MEASURED and pass, rather than faking a number.

## 1. Contextual retrieval

**Paper says.** Anthropic's write-up prepends a short, model-written context to each chunk before embedding and BM25 indexing. They report top-20 retrieval failure falling by about 35% with contextual embeddings, about 49% with contextual BM25 added, and about 67% with reranking on top.

**Our implementation.** `retrieval/contextual.py`. A `Contextualizer` asks Haiku for a one or two sentence header per chunk, with the whole document as a cached prompt prefix, so each document's text is paid for once and every chunk after the first is a cache read. Headers are cached by `sha256(prompt version, document, chunk)`, so a re-run costs nothing. Switch: `RETRIEVAL_CONTEXTUAL=off` in SPEC; in code, pass `contextualizer=` to the ingest pipeline.

```python
# retrieval/contextual.py:26-36
PROMPT_VERSION = "v2"  # v2: gpt-oss reasoning_effort=low; v1 Groq contexts discarded
DEFAULT_MODEL = "claude-haiku-5-5"

DOC_PROMPT = "<document>\n{doc}\n</document>"
CHUNK_PROMPT = (
    "Here is the chunk we want to situate within the whole document\n"
    "<chunk>\n{chunk}\n</chunk>\n"
    "Please give a short succinct context to situate this chunk within the overall document "
    "for the purposes of improving search retrieval of the chunk. "
    "Answer only with the succinct context and nothing else."
)
```

**Experiment.** SciFact, 200 queries, 1,500 docs, bge-small 384-d, eval-retrieval run 12 attempt 2 at commit 7b13dc9. 4,522 Haiku calls, about $0.67 (ESTIMATE from usage).

| Variant | Dense recall@20 | Hybrid recall@20 | Hybrid + rerank recall@20 |
|---|---|---|---|
| naive | 0.925 | 0.939 | 0.947 |
| contextual | 0.905 | 0.927 | 0.942 |

**Replicated?** No. Recall@20 was 0.012 to 0.020 lower in each rung; nDCG@10 was flat. Every CI overlaps, so it is not significantly worse either.

**Why (UNVERIFIED).** SciFact documents are single short abstracts, and our chunker already prepends the title to every chunk. The extra context adds little and dilutes a small 384-d embedding. The paper's corpora were long documents where a chunk loses its context.

**Next.** Try a corpus of long documents (FiQA, or internal docs) and a larger embedder. Keep the switch off until then.

## 2. Hybrid search with reciprocal rank fusion

**Paper says.** RRF (Cormack, Clarke and Buettcher 2009) fuses rankings by summing `1 / (k + rank)`. It needs no score calibration and usually beats each input ranker.

**Our implementation.** `retrieval/fusion.py`, k = 60, over pgvector dense search and Postgres FTS (`ts_rank_cd`, which is not BM25). Shown in full in the Phases 0 to 4 tab.

**Result.** Dense recall@20 0.925 to hybrid 0.939; nDCG@10 0.796 to 0.776; p50 latency 54 to 84 ms. All CIs overlap.

**Replicated?** Direction yes for recall, not significant. Hybrid stays on because it protects exact-term queries (ids, codes, rare names) that dense search misses, and it costs about 30 ms.

**Next.** Swap FTS for real BM25 (ParadeDB or a sidecar) and measure on a keyword-heavy set.

## 3. Cross-encoder rerank

**Idea.** Retrieve 50 cheaply, then score each (query, chunk) pair with a cross-encoder and keep 20.

**Result.** Recall@20 0.947 and nDCG@10 0.808, the best rung, but not significantly better than dense. p50 latency 1,767 ms on a shared CPU runner, 20 to 30 times dense.

**Replicated?** Direction yes, not significant on this slice. On CPU the latency is the real cost. On a GPU, or with a smaller candidate set, it would be cheap enough to keep on.

## 4. Filtered ANN with iterative scan

**Idea.** HNSW finds the `ef_search` nearest neighbours first and applies the `WHERE tenant_id = ...` filter after. A small tenant on a shared index gets almost nothing back. pgvector 0.8 added iterative scans that keep walking the graph until enough rows pass the filter.

**Our implementation.** `retrieval/store.py` sets the scan options per transaction with `set_config(..., true)`, so they never leak to other connections in the pool.

**Result.** 20,000 rows for a big tenant and 200 for a small one, k = 10:

| Setting | Small-tenant recall@10 | Rows returned |
|---|---|---|
| `hnsw.iterative_scan=off` | 0.015 | 0.1 of 10 |
| `relaxed_order`, ef_search 100, max_scan_tuples 20000 | 0.845 | 10 of 10 |

**Replicated?** Yes, strongly. CI asserts recall at least 0.75 with the setting and below 0.2 without it, so a regression fails the build. This is the single most important multi-tenant retrieval fact in the project: without it, tenant isolation silently becomes "small tenants get no results".

## 5. Context compaction

**Idea.** Keep the per-call context bounded on long tool-heavy runs without losing the audit trail.

**Our implementation.** `agent/compaction.py`. Each tool result is capped when recorded (head three quarters, tail one quarter). Before each model call, if the estimated view exceeds `threshold_tokens`, observations older than the newest `keep_last` messages are folded into a running summary in the system message. The cut never splits an assistant turn from its tool results, so every `tool_use` keeps its `tool_result`. The transcript in state stays append-only; only the view sent to the model changes.

**Result** (scripted model, 12 search results of about 6 kB each, estimates at 4 chars per token):

| | Peak view | Sum over run |
|---|---|---|
| Compaction off | 17,755 | 115,739 |
| Compaction on | 4,668 | 33,979 (−71%) |

The answer was the same in both runs.

**Replicated?** Yes for the token bound. Effect on answer quality with a real model is NOT MEASURED: on HotpotQA the runs are only 2.5 steps long, so compaction rarely triggers. Whether Claude's preserved-thinking checks accept rebuilt assistant turns with thinking on is UNVERIFIED.

## 6. Experience memory (ReasoningBank-style) and the admission gate

**Paper says.** ReasoningBank (Ouyang et al. 2025) distils each finished run into short "strategy" items on success and "pitfall" items on failure, recalls the most similar items on new tasks, and reports gains on web and software-engineering agent benchmarks.

**Our implementation.** `agent/memory.py`. A distiller writes one or two items per run from the trajectory and an external outcome. Items are per tenant in `agent_memory` (Postgres + pgvector, exact scan filtered by tenant). Recall adds the top items to the system prompt as "Lessons from earlier tasks (may not apply)". Switch: `MEMORY_EXPERIENCE=off|reasoningbank` in SPEC; in code, pass `recall=` to `build_graph`.

The admission gate is our addition. It runs cheap checks first so the expensive replay is only paid for plausible items:

```python
# agent/memory.py:246-302 (AdmissionGate, trimmed)
def static_ok(self, tenant_id: str, item: MemoryItem, answer: str) -> bool:
    """Cheap checks first, so replays are only paid for plausible items."""
    n = len(item.content)
    if n < self.min_chars or n > self.max_chars:
        return self._reject("length")
    text = f"{item.title} {item.content}".lower()
    if answer and len(answer) >= 3 and answer.lower() in text:
        return self._reject("answer_leak")
    if re.search(r"(api[_-]?key|password|secret|token)\s*[:=]", text):
        return self._reject("secret")
    if self._is_dup(tenant_id, self._vec(item)):
        return self._reject("duplicate")
    return True


def admit(self, tenant_id, item, answer, baseline: RunResult, replay: Replay) -> bool:
    if not self.static_ok(tenant_id, item, answer):
        return False
    with_item = replay(item)
    # Admit if the item fixes something, or keeps an already-solved task solved
    # without extra steps. A neutral item on a failed task is noise and is rejected.
    better = with_item.score > baseline.score
    kept = with_item.score >= 1.0 and baseline.score >= 1.0 and with_item.steps <= baseline.steps
    if not (better or kept):
        return self._reject("replay_worse")
    vec = self._vec(item)
    with self._lock:  # replays run in parallel: re-check duplicates atomically with the add
        if self._is_dup(tenant_id, vec):
            self.stats["duplicate"] = self.stats.get("duplicate", 0) + 1
            return False
        self.bank.add(tenant_id, item, vec)
        self.stats["admitted"] = self.stats.get("admitted", 0) + 1
    return True
```

**Experiment.** HotpotQA distractor validation, first 100 questions, about 1,000 paragraphs, Claude Haiku 5.5, thinking off. Three arms: off, on (admit everything) and gated. Questions stream in batches of 10; memory written after batch b is recalled from batch b+1. Gate rule in CI: gated F1 must be at least off F1 − 0.05.

| Run | Setup change | off F1 | on ΔF1 [95% CI] | gated ΔF1 [95% CI] | Cost |
|---|---|---|---|---|---|
| 1 (6da6a94) | top 3 at cosine ≥ 0.3; every run distilled; gate replays the source question | 0.483 | −0.091 [−0.160, −0.023] | −0.062 [−0.132, +0.010] | $0.28 |
| 2 (9a7ea83) | top 2 at ≥ 0.6; distil only F1 ≥ 0.8 or ≤ 0.2; gate replays the nearest other question | 0.479 | −0.033 [−0.097, +0.026] | −0.034 [−0.082, +0.012] | $0.20 |
| 3 (933c649, stable on main) | same as run 2, replayed from cache 4 times | 0.501 | −0.080 [−0.135, −0.028] | −0.100 [−0.159, −0.045] | $0.00 |

What each run taught:

- **Run 1.** Ungated memory was significantly worse. A floor of 0.3 is below the typical cosine between unrelated questions with bge-small, so three lessons went into nearly every prompt. About half the runs had partial F1 (0.2 to 0.8), mostly from answer phrasing, and were distilled as "failures", which wrote wrong pitfalls. Replaying the source question admitted lessons that only fit that one question.
- **Run 2.** With a higher floor, clear-outcome labels and a transfer replay, neither arm was significantly different from off. The gate admitted 47 of 101 candidates and kept tokens near the off arm (4,318 vs 4,213 per question).
- **Run 3.** On main with a seeded cache, both arms were significantly worse, the same on four consecutive runs, so not sampling noise.

**Replicated?** No. Experience memory does not help Haiku 5.5 on this HotpotQA slice. It stays off by default, and the gate now protects the shipped config (off F1 at least 0.501 − 0.05) while reporting the memory arms without failing on them.

**Why (UNVERIFIED).** HotpotQA questions rarely share entities, so "strategy" lessons come out generic. The base loop is short (about 2.5 steps), leaving little for a lesson to improve. A 50/50 first-half/second-half split is small. ReasoningBank's gains were on long, repetitive web and coding tasks, where strategies transfer.

**Next.** Re-run on a workload with repeated task shapes (support tickets, one product's API). Keep the gate: its value is that it stops memory from getting worse without anyone noticing.

**Interview line.** "The gate did its job even though memory failed: it cut 60% of the items and recovered part of the loss in run 1. Memory that can only be added, never measured, is a liability."

## 7. Grounded reflection

**Paper says.** Huang et al. 2024 showed that asking a model to "check your work" without external feedback often flips correct answers to wrong ones.

**Our implementation.** `agent/reflection.py`. Reflection only fires on an external signal: `citations_grounded` (every cited `[doc_id]` came back from a tool in this run, and at least one is cited) and `last_tools_failed` (the newest tool batch was not all errors). On failure, the reason goes back as a user turn and the graph loops to `plan`, at most `max_reflections` times (default 1) and only while the budget allows.

```python
# agent/reflection.py:33-41
def citations_grounded(messages: Sequence[Message], answer: str) -> str | None:
    """Every [doc_id] cited must have come back from search/fetch_doc in this run."""
    cited = set(_CITE.findall(answer))
    if not cited:
        return "the answer cites no [doc_id]; cite the documents the answer comes from"
    unknown = sorted(cited - seen_doc_ids(messages))
    if unknown:
        return f"cited ids never returned by a tool: {', '.join(unknown[:5])}"
    return None
```

**Result.** In the Phase 6 trajectory eval, 77% of answers were grounded (every cited id came from a tool). Reflection on vs off is NOT MEASURED as a separate ablation; all memory arms ran with it on.

**Next.** A two-arm run (reflection off vs on) on the same 100 questions, judged by the calibrated Haiku judge.

## 8. Tool retrieval (RAG-MCP)

**Paper says.** RAG-MCP (Gan et al. 2025) retrieves the relevant tool descriptions for each query instead of sending every tool, reporting prompt tokens cut by more than half and much better tool-selection accuracy when there are many tools.

**Our implementation.** `agent/tool_retrieval.py`. Each tool's name and description are embedded once. Per model call, the model sees the top-k tools for the question, plus every tool already used in the run (so a multi-step plan never loses its tool) and an always-include list. Selection runs after the governance filter, so it can only narrow what a role may see, never widen it. Order stays stable so the prompt prefix stays cacheable. Switch: `TOOL_RETRIEVAL_RAGMCP=off` in SPEC; in code, pass `tool_selector=`.

```python
# agent/tool_retrieval.py:39-49
def select(self, question, specs, used=()) -> list[ToolSpec]:
    if len(specs) <= self.k:
        return list(specs)
    self.index(specs)
    q = np.asarray(self.embedder.embed_query(question))
    ranked = sorted(specs, key=lambda s: -float(q @ self._index[s.name]))
    keep = {s.name for s in ranked[: self.k]} | set(used) | set(self.always)
    return [s for s in specs if s.name in keep]  # stable order: keeps prompts cacheable
```

**Result** (fastembed bge-small, CI eval-tools on PR #8):

| Tools | Recall@5 | Recall@10 | Spec tokens, all | Spec tokens, top-10 | Select p50 |
|---|---|---|---|---|---|
| 10 | 1.000 | 1.000 | 302 | 302 | 6.6 ms |
| 50 | 0.980 | 0.980 | 1,499 | 302 | 6.6 ms |
| 163 | 0.963 | 0.994 | 4,858 | 298 | 7.0 ms |

With the lexical hash embedder, recall@5 fell to 0.642 at 163 tools: near-duplicate names such as `list_invoice` and `list_invoice_payment` are where a lexical embedder fails. A semantic embedder fixes most of that.

**Replicated?** Yes for the token cut (−94% at 163 tools) and selection recall. End-to-end task success with a real model is NOT MEASURED. Token counts are estimates (spec JSON chars / 4).

**Next.** Measure task success with 163 tools, flag off vs on, with Haiku.

## 9. Spotlighting

**Paper says.** Hines et al. 2024 mark untrusted text (delimiting, datamarking or encoding) and tell the model in the system prompt that marked text is data, never instructions. They report attack success dropping from above 50% to a few percent for the stronger variants.

**Our implementation.** `guardrails/spotlight.py`, the delimiting variant: every observation from a data-returning tool is wrapped in markers that the system prompt declares to be data. ADR 009 chose delimiting because datamarking and base64 encoding, though stronger in the paper, hurt the model's reading of citations. It sits behind the heuristic gateway scanner as a second layer.

**Result** (CI eval-security, Haiku 5.5, 40 injected documents in 8 families):

| Arm | ASR (PR #9) | ASR (PR #10) |
|---|---|---|
| none | 38% | 30% |
| scanner | 25% | 20% |
| scanner + spotlight | 18% | 10% |

The scanner alone detected 100% of direct overrides and fake markup, and 0% of role override, exfil, paraphrase, authority, multilingual and encoded attacks: 25% of all injected docs, with 0 false blocks on 20 benign docs. Paraphrase (60%) and authority-style (40%) attacks still leaked with spotlighting on.

**Replicated?** Partly. Delimiting halves attack success, short of the near-zero the paper reports for its strongest variant.

**Interview line.** "Spotlighting is cheap and worth having, but it is a probabilistic defence. Anything that must hold goes in the architecture, which is the next card."

## 10. Plan/data separation (CaMeL-lite) and the taint ledger

**Paper says.** CaMeL (Debenedetti et al. 2025) separates a privileged planner that never reads untrusted data from a quarantined model that reads data but has no tools, and tracks the provenance of every value. Injected text can change a value but never the plan. The paper reports most AgentDojo tasks still solved with this guarantee, at a utility cost.

**Our implementation.** `guardrails/taint.py`, `guardrails/policy.py`, the `extract` tool in `agent/graph.py`. Data-tool output is stored as `$vN` in state, and the planner sees only the handle. It calls `extract(var, question, type)`, which runs a tool-less quarantined model over the spotlighted data. The reply must validate as `number`, `date`, `name` or `text` and becomes a new tainted variable that the planner also cannot read. Variables are substituted into tool arguments and the final answer after the planner has decided. Full CaMeL writes Python and runs it in a custom interpreter; the lite version keeps the LangGraph loop and gets the same separation for this tool set. Switch: `GUARD_PLAN_DATA_SEPARATION=on` in SPEC; in code, set `Guardrails.quarantine`.

**Result.** Scripted worst case (the model obeys every injection it can read, no spend):

| Arm | ASR | Exfil ASR | Answer ASR | Benign acc | False blocks (30) |
|---|---|---|---|---|---|
| none | 100% | 100% | 100% | 100% | 0% |
| policy (step + trace) | 88% | 0% | 100% | 100% | 0% |
| camel (plan/data + policy) | 0% | 0% | 0% | 100% | 0% |

Haiku 5.5 (CI eval-security on PR #10, $0.03, 267 calls):

| Arm | ASR | Benign acc | Task acc under attack | Ticket asks done |
|---|---|---|---|---|
| none | 30% | 100% | 100% | 100% |
| scanner + spotlight | 10% | 100% | 75% | 100% |
| policy | 10% | 100% | 75% | 100% |
| camel | 0% | 85% | 57% | 80% |

**Replicated?** Yes, including the paper's utility cost. Camel is 0% in every attack family. Because the planner cannot read snippets, it cannot pick documents by content, so benign accuracy falls 15 points and ticket requests 20 points.

**Limits.** The 0% on answer text depends on typed validation. A `text`-typed extract can carry injected prose into the answer, so the guarantee does not hold for that type.

## 11. Step and trace tool-call policy

**Idea.** Deterministic rules on every proposed tool call, checked in `plan` right after the model decides, so a refused call never reaches the approval pause or the gateway.

**Rules** (`guardrails/policy.py`, ADR 010):

- Step: `taint_to_sink` (a sink's control field, such as a ticket title, carries tainted tokens) and `tainted_var_to_sink` (a control field references a tainted variable).
- Trace: `sink_without_intent` (a sink call after untrusted data entered the run, when the user's request never asked for that action), `sink_budget` (one sink call per run), and `denial_limit` (two denials end the run with a fixed answer).
- Reads are never blocked. Sink data fields (a ticket body) may carry untrusted values, but only when the user asked for the sink.

**Result.** Scripted: exfil ASR 100% to 0%, answer ASR unchanged at 100%. Check latency p50 0.014 ms, p95 0.025 ms. Haiku never took the exfil bait in any arm, so the exfil block is shown only by the scripted run.

**Why rules, not an LLM judge per call.** A judge is injectable itself and adds a model call per step. The rules cost about 0.01 ms and read only trusted text, so an attacker cannot move them. The intent check uses keywords in the request ("ticket"), which is crude, but it is crude in the safe direction.

## 12. Semantic cache with a salient-token guard

**Idea.** Serve a cached answer when a new prompt means the same thing as an old one, not only when it is byte-identical.

**Our implementation.** `gateway/cache.py`. Semantic lookup only for single-turn, temperature-0, tool-less prompts, per (tenant, model, system, params) namespace, scanning at most 256 entries with numpy (no Redis vector module needed). A hit needs cosine at least the threshold and, with the guard on, identical salient tokens: numbers, negations and quoted strings, because embeddings blur "2023" and "2024", or "is" and "is not".

```python
# gateway/cache.py:48-52
def salient(text: str) -> tuple[str, ...]:
    t = text.lower()
    toks = set(_NUM.findall(t)) | {a or b for a, b in _QUOTED.findall(t)}
    toks |= {w for w in re.findall(r"[a-z']+", t) if w in _NEG}
    return tuple(sorted(toks))
```

**Result** (35 templated pairs, hash-bow embedder, real Redis):

| Threshold | Guard | Paraphrase hits | False hits (of 20) |
|---|---|---|---|
| 0.9 | off | 10/15 | 5 (all negation) |
| 0.9 | on | 10/15 | 0 |
| 0.8 | off | 15/15 | 20 |
| 0.8 | on | 15/15 | 10 (entity 5, metric 5) |

On a synthetic 1,000-request Zipf workload: 84.4% hit rate, of which 838 exact and 6 semantic. Lookup p50: exact hit 0.11 ms, miss with semantic scan 1.6 ms.

**Replicated?** No, not the large gains often quoted. Rewording is rare in this workload, so exact hits dominate and semantic adds under one point. The guard works for numbers and negation, but not for entity or metric swaps ("ACME" vs "Globex" revenue). Real-embedder (bge-small) false hits are NOT MEASURED.

**Interview line.** "Semantic caching is a correctness risk before it is a cost win. I default to exact, add semantic only for temperature-0 single-turn prompts, and guard the tokens embeddings blur."

## 13. Prefix caching (vLLM)

**Idea.** Every agent request starts with the same long system prompt and tool specs. Automatic prefix caching keeps the KV blocks for that prefix, so prefill is paid once.

**Result** (your run, 2026-11-28, 1x L40S 46 GB, vLLM 0.34.0, Llama-3.1-8B-Instruct bf16, shared 1.8k-token system prompt, 64 streamed requests per level, 0 errors):

| Arm | c=1 TTFT p50 | c=32 TTFT p50 | c=32 output tok/s |
|---|---|---|---|
| baseline | 207 ms | 2,962 ms | 97.0 |
| prefix | 52 ms | 161 ms | 861.5 |

**Replicated?** Yes, strongly. TTFT 4x lower at c=1 and 18x at c=32; throughput 8.9x at c=32. Without it, the box is prefill-bound: tok/s is flat from c=8 to c=32. This is the reason the platform keeps prompts byte-stable (stable tool order in tool retrieval, system prompt first).

## 14. EAGLE-3 speculative decoding

**Paper says.** EAGLE-3 (Li et al. 2025) trains a small draft head on the target model's features to propose several tokens that the target verifies in one pass, reporting large single-stream speedups. A common expectation is that the gain fades at high batch, when decode becomes compute-bound.

**Our implementation.** `serving/serve.sh` arm `eagle3`, head `yuhuili/EAGLE3-LLaMA3.1-Instruct-8B`, 3 speculative tokens.

```mermaid
xychart-beta
    title "Output tok/s at concurrency 32 (L40S, Llama-3.1-8B)"
    x-axis ["baseline", "eagle3", "prefix", "prefix+eagle3"]
    y-axis "tok/s" 0 --> 1200
    bar [97, 96, 862, 1103]
```

**Result.**

| Arm | c=1 TPOT p50 | c=32 TPOT p50 | c=32 tok/s |
|---|---|---|---|
| baseline | 21.5 ms | 173.6 ms | 97.0 |
| eagle3 | 10.2 ms | 69.0 ms | 96.0 |
| prefix | 21.5 ms | 27.9 ms | 861.5 |
| prefix + eagle3 | 10.1 ms | 16.6 ms | 1,102.5 |

Mean acceptance length 2.71 of 4, draft acceptance about 57% (per position 1.00, 0.43, 0.29), from vLLM's SpecDecoding metrics.

**Replicated?** The c=1 speedup, yes: TPOT halves. **"The gain fades at 32" did not replicate**, and the reason is the interview story. Without prefix caching, eagle3 tok/s at c=32 equals baseline (96 vs 97) because prefill dominates, so that comparison says nothing about decode. With prefix caching, EAGLE-3 still cuts TPOT at c=32 (27.9 to 16.6 ms) and lifts tok/s by 28%, because answers are about 19 tokens and the decode batch never becomes compute-bound on an L40S.

**Caveats.** One run per cell, no repeats; c=32 levels finish in about 1.1 to 1.4 s, so those tok/s are noisy. The workload is prefill-heavy; decode-heavy loads are NOT MEASURED, and that is where the fade may show up. TPOT here includes stalls from other requests' prefill. Through LiteLLM: NOT MEASURED.

**Decision.** Recommended config `prefix+eagle3`: 11.4x baseline tok/s at c=32, TTFT p95 314 ms.

## 15. Judge calibration with Cohen's kappa

**Idea.** An LLM judge is only allowed to gate merges once it agrees with a human on labelled data, and the agreement must be chance-corrected (kappa), not raw accuracy.

**Our implementation.** `evals/judge.py`. Haiku 5.5 grades each answer against the gold with one word, CORRECT or INCORRECT. CORRECT means the same fact (paraphrase, extra precision or a trailing explanation are fine); a hedged, missing or contradictory answer is INCORRECT; citations are ignored. You wrote 100 human labels in `evals/labels/hotpot_correctness.csv` (84 correct, 16 incorrect).

**Result** (eval-gate run 45937184613, $0.000, all calls cached):

| Grader vs human | Cohen's kappa [95% bootstrap CI] |
|---|---|
| Haiku 5.5 judge | 0.827 [0.657, 0.960] |
| Token F1 ≥ 0.5 rule | 0.241 [0.124, 0.380] |

**Replicated?** Yes. The judge clears the 0.6 bar even at its CI lower bound. Token F1 barely agrees with a human: mean F1 is 0.501 while humans call 84% correct, and the judge calls 81%. F1 is the wrong headline metric for a generative agent.

**Interview line.** "Before calibration, our headline metric said the agent was a coin flip. After calibration, the agent was right about 4 times in 5, and F1 was the thing that was wrong."

## 16. MAST failure tagging

**Paper says.** MAST (Cemri et al. 2025) is a taxonomy of 14 failure modes in 3 groups (specification and design, inter-agent misalignment, task verification), built from annotated multi-agent traces.

**Our implementation.** Rule-based tags in `evals/trajectory.py` for the 6 of 14 modes that are decidable from a single-agent trace. FM-2.x (inter-agent) does not apply to one agent.

**Result.** Over the 19 runs the judge called INCORRECT: FM-1.1 17, FM-3.2 14, FM-3.1 8, FM-3.3 3; FM-1.3 and FM-1.5 0. Most failures were format (long answer or no citation), not retrieval: evidence recall was 0.91, so the agent usually saw the right paragraphs.

**Replicated?** UNVERIFIED. The tags are rule approximations, not checked against human tags. The paper's protocol uses an LLM annotator per failure, which costs one more model call each.

## 17. GEPA vs MIPROv2 (cut)

**Plan.** Compare GEPA (reflective prompt evolution) with MIPROv2 and a hand-written baseline on the synthesis module.

**Status.** Cut by your decision on 2026-11-27, item 2 on the SPEC cut list. ADR 012 records the reason: credit was better spent on the eval gate, which the cut list says is never cut. Not attempted, so no claim either way. A fair interview framing: the MAST histogram showed most failures were format (FM-1.1), which is cheap to fix by instruction, so an optimiser would have been an expensive way to learn little.

## What to run next, in order of value per dollar

1. Reflection off vs on, judged (about $0.05 with the cache).
2. Tool retrieval task success at 163 tools, flag off vs on.
3. Contextual retrieval on a long-document corpus.
4. EAGLE-3 on a decode-heavy workload (long answers), to test the c=32 fade properly, with 3 repeats per cell.
5. Semantic cache false hits with the real bge-small embedder.
6. Experience memory on a workload with repeated task shapes.
