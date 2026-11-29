# Debugging war stories

Every incident below really happened in this project and is recorded in a commit message, an ADR, `docs/handoff.md` or `docs/RESULTS.md`. Each one is told the same way: the symptom you saw, how it was debugged, the root cause, the fix, the guard that stops it coming back, and the lesson. The first six are the ones to tell in a behavioural round. The rest are a catalogue by phase, ending with the AWS burst.

## How to tell one in two minutes

1. **Symptom** in one sentence, with the number ("1 of 40 messages vanished").
2. **Why it mattered** (data loss, a silent wrong answer, a blocked release).
3. **The debugging path**: the hypothesis you killed first, and the evidence that pointed to the real cause.
4. **Root cause** in one sentence.
5. **Fix and guard**: the change, and the test or CI check that now fails if it comes back.
6. **Lesson** you now apply everywhere.

```mermaid
flowchart LR
    S["Symptom with a number"] --> R["Reproduce it on demand"]
    R --> H["List hypotheses, cheapest to test first"]
    H --> E["Collect evidence: logs, describe, counts over N trials"]
    E --> C["Root cause in one sentence"]
    C --> F["Fix"]
    F --> G["Guard: a test, CI assertion or preflight check"]
    G --> L["Lesson written into the ADR or runbook"]
```

## Story 1: the checkpoints that were not there (Phase 2B)

**Symptom.** The Phase 2A kill/resume test passed 10 of 10. When Phase 2B scaled it to 30 trials, 8 of 30 runs killed with SIGKILL had no checkpoint to resume from.

**Debugging path.** Scaling the trial count exposed it: 10 trials had hidden a failure rate of about 1 in 4. LangGraph's durability modes explained it, and re-running the same 30 trials with each mode confirmed the cause (async 8 of 30 lost, sync 0 of 30).

**Root cause.** LangGraph's default `durability="async"` writes the checkpoint for step N while step N+1 is already running. A worker killed inside that window loses step N. The original 10 of 10 was luck.

**Fix and guard.** `durability="sync"` is passed on every invoke and stream of a checkpointed graph (`agent/runner.py`), and the kill/resume test runs 30 trials. After the fix: 0 of 30 failed, 30 of 30 resumed correctly, at about 2.4 ms checkpoint overhead per super-step (2.2 ms with async).

```python
# agent/runner.py:12-16
# LangGraph's default durability is "async": the checkpoint for step N is written while step
# N+1 runs, so a worker killed in that window loses it. Measured: 8 of 30 kill/resume trials
# found nothing to resume with "async", 0 of 30 with "sync". Pass DURABILITY on every
# invoke/stream of a checkpointed graph.
DURABILITY: Literal["sync"] = "sync"
```

**Lesson.** A small-N pass on a timing bug is not evidence. Defaults in agent frameworks are tuned for latency, not durability, so read what "durable" means in your framework before you promise resume.

## Story 2: the message that vanished (Phase 1B)

**Symptom.** CI integration on a fresh database lost 1 of 40 ingest messages. The job row stayed `queued` forever, and there was nothing in the DLQ.

**Debugging path.** The reasoning that finds it: a message that is neither processed nor dead-lettered must have been acked, so look for an exception that escapes before the job is claimed. The error was a `UniqueViolation` on `pg_type` during worker startup.

```mermaid
sequenceDiagram
    participant Q as RabbitMQ
    participant W1 as Worker thread 1
    participant W2 as Worker thread 2
    participant PG as Postgres (fresh)
    Q->>W1: deliver message A
    Q->>W2: deliver message B
    W1->>PG: CREATE TABLE IF NOT EXISTS chunks
    W2->>PG: CREATE TABLE IF NOT EXISTS chunks
    PG-->>W2: UniqueViolation on pg_type
    Note over W2: exception escapes before the job is claimed
    W2->>Q: ack (Celery default on failure)
    Note over Q,W2: message B is gone, job stays queued
```

**Root cause.** Four worker threads raced on `CREATE TABLE IF NOT EXISTS`, which is not safe under concurrency in Postgres (two sessions can both pass the existence check, and one fails on the catalog's unique index). The exception escaped before the job was claimed, and Celery acks a failed task by default, so the message was lost.

**Fix and guard** (commit 251a7b5). Migrations hold a transaction-scoped advisory lock. Worker dependencies are built once under a lock. A DB error before the claim retries. And `task_acks_on_failure_or_timeout=False` sends any escaped failure to the DLQ instead of acking it away. Regression test: 16 concurrent migrations on fresh tables.

```python
# retrieval/store.py:56-60 (same pattern in apps/ingest/jobs.py and agent/memory.py)
# EXISTS otherwise hit unique violations on pg_type. Safe behind PgBouncer (xact-scoped).
with psycopg.connect(self.dsn, prepare_threshold=None) as conn, conn.transaction():
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('pap.migrate.chunks'))")
    conn.execute(SCHEMA.format(dim=int(self.dim)))  # dim is an int, not user input
```

**Lesson.** `IF NOT EXISTS` is not a lock. Any startup migration run by more than one process needs a lock, and the transaction-scoped variant is the one that is safe behind PgBouncer in transaction mode. The same lock was then put in front of LangGraph's `saver.setup()` in Phase 2 before it could bite. And never let a task framework ack a message whose work did not happen.

## Story 3: the metric that lied (Phase 6)

**Symptom.** Mean token F1 on HotpotQA was 0.501, which reads as "the agent is a coin flip". Yet the Haiku judge called 81 of 100 answers correct. One of the two graders was badly wrong.

**Debugging path.** You wrote 100 human labels (84 correct, 16 incorrect). Both graders were then scored against them with Cohen's kappa.

**Root cause.** Token F1 punishes correct answers that are phrased differently or carry an explanation. Kappa against humans: F1 ≥ 0.5 rule 0.241, Haiku judge 0.827 [0.657, 0.960].

**Fix and guard.** The judge became a gated metric once it cleared kappa 0.6 at its CI lower bound. The per-question baseline (`evals/baselines/agent_off.json`) now drives a paired-bootstrap gate.

**Lesson.** Calibrate the grader before you trust the grade. The agent was right about 4 times in 5; the metric was what was wrong.

## Story 4: the flaky eval gate (Phases 2B and 3C)

**Symptom.** PR #8 changed nothing in the memory path, yet `eval-gate:agent` went red (gated −0.084 F1, CI [−0.139, −0.034]). The same code had passed on PR #5.

**Debugging path.** The run log showed 933 fresh Haiku calls ($0.19) where a re-run should have been replayed from cache. The response cache lives in the GitHub Actions cache, which a new PR branch could not read, and failed jobs do not save caches. So every new PR re-sampled the model, and the memory arms are noisy across fresh samples.

**Root cause.** Two things at once: model sampling noise (the off arm moved 0.483 to 0.479 F1 between runs with identical code) and a gate rule (fixed tolerance on a mean) that has no notion of variance.

**Fix and guard.** Main seeds the response cache and red runs save it, so unchanged prompts reproduce instead of re-rolling (Run 3 came back identical on 4 consecutive runs at $0.00). The gate became a paired bootstrap on per-question deltas (ADR 012). And because a gate on an off-by-default feature was only blocking unrelated merges, it now gates the shipped config (memory off, F1 at least 0.501 − 0.05) and reports the memory arms without failing on them (ADR 005).

**Lesson.** An LLM eval in CI needs three things or it will be flaky: a response cache so unchanged code replays, a paired statistical test, and a gate on what you actually ship.

## Story 5: pods that would not start on EKS (Phase 8)

**Symptom.** On your EKS run, the api and mock-llm pods sat in `CreateContainerConfigError`.

**Debugging path.** `kubectl describe pod` gives the reason: the pod requires `runAsNonRoot`, and the image's user is a name, not a number. Two shortcuts do not work here, and the runbook now warns about both: a hand `kubectl patch` is reverted by Argo CD's selfHeal within seconds, and a rebuilt image cannot reuse its tag because the ECR repository's tags are immutable.

**Root cause.** The Dockerfile used a named `USER app`. Kubernetes cannot prove a named user is non-root, so `runAsNonRoot: true` refuses to start it. Docker and compose never check this, so it only surfaced on a real cluster.

**Fix and guard** (commit 470f25f). The chart sets `runAsUser` and `runAsGroup: 999`, the uid the existing image already used, and the Dockerfile pins `--uid 999`. The runbook now says: do not `kubectl patch` under Argo selfHeal, fix the chart on a branch and point the Argo app at it; a rebuilt image needs a new tag. Right after, the api crashed on `PAP_ENV: burst`, which is not a member of the `Settings.env` Literal; it became `staging` (commit 5b7c1db). 2 tests cover both.

**Lesson.** With GitOps, the cluster is not where you fix things. Use numeric uids in images meant for Kubernetes, and validate the chart's env values against the app's settings schema in CI.

## Story 6: the restore drill that took 429 seconds (Phase 8)

**Symptom.** The pgBackRest restore drill eventually passed (`marker_found: 1`), but `rto_seconds` was 429, and on the way `stanza-create` exited with code 31.

**Debugging path.** Three separate problems, peeled off in order:

1. The drill script's `kubectl wait -l` failed instantly. PGO creates the backup Job a few seconds after the annotation, and `kubectl wait` with a label selector fails at once on zero matches. Fix: poll until the Job exists, then wait (commit 260bde8).
2. `stanza-create` exited with code 31. The IRSA role was annotated only on the pgBackRest ServiceAccounts, but `stanza-create` runs in the Postgres instance pod, under the instance ServiceAccount, which had no role.
3. About 5 minutes of restore retries failed for the same reason before the role was added by hand, which is what inflated the RTO.

**Root cause.** In Crunchy PGO, `backups.pgbackrest.metadata` only reaches the backup ServiceAccounts. Cluster-wide `spec.metadata` reaches the instance ServiceAccount too.

**Fix and guard** (commit 85dc910). The role annotation moved to `PostgresCluster` `spec.metadata` in both the chart and the restore cluster.

```yaml
# deploy/helm/pap/templates/postgres.yaml (the fix)
  {{- with $pg.pgbackrest.serviceAccountAnnotations }}
  # Cluster-wide metadata reaches the instance ServiceAccount too: stanza-create runs in the
  # instance pod, and with only backups.pgbackrest.metadata it had no IRSA role (exit 31 on EKS).
  metadata:
    annotations: {{- toYaml . | nindent 6 }}
  {{- end }}
```

**Honest number.** The clean restore (pod run about 45 s plus instance ready about 15 s) is about 60 s, estimated from pod ages, not measured by the script, on a 10 GiB volume and a near-empty database. It is a floor, not a production RTO. Re-measuring on a clean run is an open follow-up.

**Lesson.** A backup you have not restored is not a backup, and the first restore always finds something. Know which pod does each step, because IAM is per ServiceAccount.

## Catalogue by phase

### Phase 0: skeleton and CI

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| Trivy step failed in CI | `trivy-action@0.33.1` does not exist | Run Trivy from a pinned image (commit 8367997) | Pin to things that exist; check the tag first |
| Local Trivy found a HIGH CVE in the image | `libzstd1` CVE-2026-124851 in the base image | Runtime stage runs `apt-get upgrade` and fails if the index cannot be fetched | Slim base images still need security updates at build time |
| Langfuse S3 uploads 500'd, no observations arrived | SeaweedFS `s3-init` ran before the filer was ready; `weed shell` exited 0 without creating the bucket | Verify with `s3.bucket.list` and retry (commit 955a7fc) | Exit code 0 is not proof the work happened; verify the effect |
| MinIO images would not pull | Images unpullable from the sandbox | SeaweedFS instead (ADR 001) | Have a second choice for every infra image |
| The legacy `/api/public/traces` read API was missing | Langfuse v4 is `events_only` | Use `/api/public/v2/observations` (ADR 001) | Major versions move read APIs; test against the pinned version |

### Phase 1: retrieval and ingestion

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| SciFact download 404 in CI, fallback timed out | Hard-coded BeIR resolve URL moved | Read paths from the Hugging Face tree API, try BeIR then mteb mirrors, name every mirror tried on failure (commit 117634c) | Datasets move; discover, don't hard-code |
| Contextual run crashed after the naive rows were measured | Groq returned 404 for `llama-3.1-8b-instant` (not available to the account) | Resolve the model against `/models` with a fallback list; a failed variant writes NOT MEASURED rows instead of losing the report (commit 579a163) | Never lose measured data because a later arm failed |
| Run 10 gave up after 8 retries | Groq's 8k tokens-per-minute limit | Per-minute 429s wait within the run deadline without using the 5xx retry budget; account ids are stripped from error bodies (commit 6a3b9cf) | Rate limits and server errors need different retry policies |
| 23 contexts possibly truncated | `gpt-oss` reasoning tokens counted against output | `reasoning_effort=low`, reasoning excluded; `PROMPT_VERSION` v2 discards the v1 contexts (commit 540aa08). Later you switched to Haiku because the free tier was too rate-limited | Version your prompt in the cache key so a fix invalidates bad entries |
| Small tenant got 0.1 of 10 results | HNSW filters after the graph search | `hnsw.iterative_scan=relaxed_order` per transaction; CI asserts recall at least 0.75 | Test multi-tenant recall with a big and a small tenant on one index |
| 1 of 40 messages lost | Migration race plus ack on failure | Story 2 | |
| `compose up --wait` failed on the ingest worker | A service with its healthcheck disabled fails `--wait` | Worker healthcheck answers `celery inspect ping` (commit 642e4d2) | Every compose service needs a real healthcheck |

### Phase 2: agent loop and memory

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| 8 of 30 kills had no checkpoint | Async durability | Story 1 | |
| Ungated memory lowered F1 by 0.09 | Recall floor 0.3 below the unrelated-question cosine; partial-F1 runs labelled as failures; gate replayed the source question | Floor 0.6, distil only clear outcomes, replay the nearest other question (Research lab, card 6) | Every threshold on an embedding needs calibrating against that embedder |
| Gate on memory blocked unrelated merges | Gating an off-by-default feature | Gate the shipped config; report the memory arms (ADR 005) | Gate what you ship |

### Phase 3: governance, MCP, A2A

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| pip-audit flagged five CVEs in `mcp` 2.0.1 | SPEC pinned `2.0.*` | Pin moved to `mcp[cli]==2.3.*` with an ADR (ADR 007, commit 68e3685); also turned on `validate_token_resource` | A pin change is a decision; record it |
| A top-level `a2a/` package would break imports | It shadows the SDK's `a2a` module | Package named `agent_a2a/` (ADR 008) | Never name a local package after a dependency |
| The library's `@guard` decorator could not carry request context | It cannot attach `session_id`, `request_id` or `traceparent` to audit rows | Call `check_call`, `check_result` and `record` directly (ADR 006) | Wrap a library at the level that keeps your context |

### Phase 4: gateway

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| Compose smoke's first authed `/v1/chat/stream` call 500'd | fastembed installed but bge-small weights not downloadable; only `ImportError` was caught | Fall back to exact cache on any embedder load error, logged (commit 09ca0f2) | Optional features must degrade, not crash |
| LiteLLM version choice | 1.107.0 pulled from PyPI and banned; 1.97.0 has GHSA-7hp6-4w63-5g45 | Pin 1.110.0, not the 2-day-old 1.111.0: a one-week cooldown (ADR 011) | Cool down new releases of packages with a supply-chain history |
| Semantic cache false hits | Embeddings blur numbers and negation | Salient-token guard; threshold 0.9 had 0 of 20 false hits (Research lab, card 12) | |

### Phase 5: guardrails

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| Heuristic scanner caught 25% of injected docs | Pattern rules only catch direct overrides and fake markup | Spotlighting, then plan/data separation (ADR 009, ADR 010) | Detection is a filter, not a defence |
| Paraphrase attacks still leaked 60% with spotlighting | Delimiting is probabilistic | CaMeL-lite: 0% in every family, at 15 points of benign accuracy | Move what must hold into the architecture |

### Phase 7: vLLM on a rented GPU

| Symptom | Root cause | Fix | Lesson |
|---|---|---|---|
| Every arm would fail at startup (caught before the GPU run) | `--disable-log-requests` was removed in vLLM 0.34 (checked against v0.34.0 `arg_utils.py`) | Flag dropped; `run_all.sh` writes `did_not_run` for a dead arm instead of hanging (commit 9b0fddb) | Read the pinned version's argument parser, not the docs of the latest |
| First RunPod run: all four arms "did not run" | Exports made before `tmux new` were lost inside tmux, and `vllm` was not on PATH after `uv sync` | Start tmux first; vLLM in its own venv (`/opt/vllm`); bench runs with `uv run --no-sync` | Rented boxes need a checklist that starts from an empty shell |
| "Compiling model again due to a load failure ... Bad address" | torch AOT compile cache | Harmless: vLLM recompiles, costing startup time only | Check whether a scary log line changes the result before chasing it |
| `EngineDeadError` at the end of `prefix+eagle3` | Raised during our own kill of the server, after the last `200 OK` | Harmless; bench errors = 0 | Line up log timestamps with your own actions |

## The AWS burst: twelve problems in one day (Phase 8)

Everything here was found either while preparing the runbook or during your run on 2026-11-28, and every fix is merged (PRs #25 and #27).

1. **Terraform version.** `~> 1.13.0` needs Terraform 1.13.x. The preflight checks tool pins first.
2. **AWS CLI pager hung the scripts.** CLI v2 opens a pager. Both scripts set `AWS_PAGER=""`.
3. **CRLF scripts on Windows checkouts.** `.gitattributes` forces `*.sh eol=lf`, the preflight checks for CRLF, and the runbook says clone under `~` in WSL2, not `/mnt/c`.
4. **Locust got 401 on every request.** A second terminal without the env file made Locust sign tokens with its fallback secret. Fix: one `~/pap-burst.env` sourced in every terminal, with `LOAD_JWT_SECRET` in it.
5. **The Free plan refused the t3.large node group.** Upgrade to the Paid plan before step 3; the credits carry over (PR #27).
6. **ECR repository name.** The repo is `pap-burst/pap-api`, not `pap-api`, so `aws ecr --repository-name` needs `${ECR#*/}` (PR #27).
7. **`runAsNonRoot` with a named user.** Story 5.
8. **`PAP_ENV=burst` crashed the api.** Not a valid `Settings.env` value; now `staging`.
9. **Argo selfHeal reverted hand patches, and ECR tags are immutable.** Fix the chart on a branch; bump the image tag.
10. **Chaos Mesh webhook said Forbidden.** Its RBAC webhook ignores EKS access entries. `burst_up.sh` installs it with `dashboard.securityMode=false` (commit 2f70f9c).
11. **The restore drill raced PGO and lacked IRSA on the instance ServiceAccount.** Story 6.
12. **0.24% of requests failed while pods were killed.** All ALB 502 (198) and 504 (122): pods were killed while the ALB still routed to them, because the chart has no `preStop` drain and uses the default deregistration delay. It passed the bar (under 1%, p95 430 ms vs 390 baseline). Fix candidate: a `preStop` sleep and a pod readiness gate. NOT MEASURED after a fix.

Two smaller runbook fixes from the same day: create `deploy/results` before Locust writes its CSVs, and `kubectl -w` watches one resource type at a time.

## Patterns worth naming in an interview

- **Races on "create if missing".** Stories 1 and 2, and the restore drill's Job race. Concurrency bugs that only show on a fresh database or a fresh cluster. Fix with locks, polling for existence, and N-trial tests.
- **"Exit 0" is not success.** SeaweedFS init, `kubectl wait -l` on zero matches, Celery acking a failed task. Verify the effect, not the return code.
- **Defaults tuned for demos.** Async durability, Celery ack on failure, HNSW post-filtering, a named Docker user. Each is fine on a laptop and wrong in production.
- **Real infrastructure finds what mocks cannot.** Five of the Phase 8 bugs never showed in compose or in CI's static manifest checks (helm lint, kubeconform): `runAsNonRoot`, EKS access entries, IRSA per ServiceAccount, ALB deregistration, and Free-plan limits.
- **Measurement bugs are bugs.** Token F1, a fixed-tolerance gate, an RTO inflated by retries. Each was fixed by measuring the measurement.
