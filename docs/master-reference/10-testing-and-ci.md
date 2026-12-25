# Testing and CI

How this project gets checked, from a one-second lint to a day on AWS. It covers what runs on every pull request, what runs only when certain files change or when you start it, how to run each check yourself, the numbers the checks produced and what is still not covered. Every command here was copied from a workflow, a script or `pyproject.toml`, and every count is from the repo at the time of writing.

## How to use this tab

| If you want to | Read |
|---|---|
| Explain the testing strategy in two minutes | The layers at a glance, then How a PR gets checked |
| Know what a red check on a PR means | Every workflow, one card each |
| Run a check on your laptop | Run it yourself |
| Answer "how do you test an LLM app without paying for the LLM?" | Fakes and test helpers |
| Quote a latency or quality number | Benchmarks and drills, Evals as tests |
| Be honest about gaps | What is not tested |

## The layers at a glance

The idea is a cost ladder. Cheap checks run on every change and catch most mistakes. Expensive checks run only when the code they cover changes, or by hand, and the ones that spend money have a hard dollar cap.

| # | Layer | Tools | What it proves | When it runs | Cost |
|---|---|---|---|---|---|
| 1 | Static checks | ruff check, ruff format --check, mypy strict | Style, likely bugs, security lint, async misuse, type errors | Every PR and push to main; pre-commit on your machine | Free |
| 2 | Unit tests | pytest, pytest-asyncio | Logic, with fakes for the LLM, the embedder, Keycloak and S3 | Every PR and push to main | Free |
| 3 | Integration tests | pytest -m integration | The same code against real Postgres + pgvector and RabbitMQ | Every PR and push to main | Free |
| 4 | Stack smoke | compose_smoke.sh, keycloak_smoke.sh | The images build, the whole stack boots, telemetry flows end to end, auth works | Every PR | Free |
| 5 | Supply chain and config scans | pip-audit, Trivy | No known HIGH or CRITICAL CVEs, no risky config, no committed secrets | Every PR, and Mondays 06:00 UTC | Free |
| 6 | Infra checks | terraform fmt and validate, tflint, helm lint, kubeconform | Terraform and Kubernetes manifests are valid | PRs that touch deploy/ or the burst scripts | Free |
| 7 | Evals | evals.retrieval, evals.agent, evals.gate, evals.security, evals.tools | Quality: recall, answer accuracy, attack success rate, tool recall | PRs that touch the code they measure, or by hand | Capped, cents to $2 |
| 8 | Benchmarks | scripts/bench_*.py, serving/bench.py | Latency and overhead of each layer | By hand (probe latency also runs in compose-smoke) | Free, except the GPU run |
| 9 | Load and resilience drills | Locust, KEDA, Chaos Mesh, pgBackRest | Holds 100 users, scales out, survives pod kills, restores from backup | Once, on EKS in Phase 8 | Paid AWS time |

```mermaid
flowchart LR
    A["Static checks<br/>seconds"] --> B["Unit tests<br/>193 tests"]
    B --> C["Integration tests<br/>13 tests, real PG + RabbitMQ"]
    C --> D["Compose smoke<br/>whole stack"]
    D --> E["Evals<br/>quality, capped spend"]
    E --> F["Benchmarks<br/>latency"]
    F --> G["Load and chaos on EKS<br/>once"]
```

## How a PR gets checked

Six checks run on every PR, even a docs-only one: two from `ci`, one from `compose-smoke` and three from `security`. That is why PR #28 and PR #29 each showed 6 green checks. The rest start only when their paths change.

```mermaid
flowchart TD
    PR["PR opened or updated"] --> ALL
    subgraph ALL["Every PR: 6 checks"]
        C1["ci / lint-type-test"]
        C2["ci / integration"]
        C3["compose-smoke / smoke"]
        C4["security / pip-audit"]
        C5["security / trivy-image"]
        C6["security / trivy-config"]
    end
    PR --> P{"Which paths changed?"}
    P -->|"agent, evals, retrieval"| G["eval-gate"]
    P -->|"retrieval, evals/retrieval"| R["eval-retrieval"]
    P -->|"guardrails, evals/security, sentinel.yaml"| S["eval-security"]
    P -->|"agent/tool_retrieval.py, evals/tools"| T["eval-tools"]
    P -->|"deploy/terraform, helm, argocd, chaos, pgbackrest, burst scripts"| I["infra"]
    ALL --> M["You review and merge"]
    G --> M
    R --> M
    S --> M
    T --> M
    I --> M
    H["Started by hand only"] --> EA["eval-agent: memory ablation"]
    W["Mondays 06:00 UTC"] --> C4
```

Shared settings across the workflows:

- Runners are `ubuntu-24.04` in 11 jobs and `ubuntu-latest` in 2.
- uv `0.11.32` comes from `astral-sh/setup-uv@v7`, and every install is `uv sync --frozen`, so CI uses exactly `uv.lock`.
- Seven workflows set a `concurrency` group with cancel-in-progress, so a new push cancels the old run instead of queueing behind it. `infra` and `security` do not.
- Permissions are read-only (`contents: read`). No workflow can push or comment.
- Only two repository secrets exist: `ANTHROPIC_API_KEY` (used by four eval workflows) and `GROQ_API_KEY` (eval-retrieval only).

## Every workflow, one card each

### ci.yml

- **Triggers:** every pull request, and push to main.
- **Job `lint-type-test`** (10 min timeout, Redis 7.4 service, `PAP_TEST_REDIS_URL=redis://localhost:6379/0`): `uv sync --frozen --python 3.12`, `ruff check .`, `ruff format --check .`, `mypy apps retrieval evals agent mcp_server agent_a2a guardrails gateway serving`, `pytest -q`.
- **Job `integration`** (15 min timeout): services `pgvector/pgvector:0.8.6-pg17` (user, password and db all `t`) and `rabbitmq:4.2-management-alpine`, with `PAP_TEST_DATABASE_URL=postgresql://t:t@localhost:5432/t` and `PAP_TEST_BROKER_URL=amqp://guest:guest@localhost:5672//`. It runs `uv run pytest -q -m integration -s`.
- **Red means:** a lint, format or type error, or a failing test. The log line names the file and test.

### compose-smoke.yml

- **Triggers:** every pull request, and by hand (input `llmobs`, default true).
- **Job `smoke`** (20 min timeout): builds `pap-api:dev` and `pap-litellm:dev` with the GitHub Actions layer cache, runs `scripts/compose_smoke.sh --llmobs`, then `scripts/keycloak_smoke.sh`, then `scripts/bench_probes.py -n 500` into the step summary. It always prints the last 200 log lines and runs `down -v` at the end.
- **What the smoke asserts:** `/healthz` says ok, `/readyz` says ready, 10 traced pings, the collector accepted spans (`otelcol_receiver_accepted_spans_total` on :8888), Prometheus scrapes the `pap-api` target, Grafana serves the `pap-api` dashboard, LiteLLM falls back from `mock-flaky` (503) to `mock`, the `local-vllm` route answers (from the mock), streaming yields chunks, `/key/generate` with the master key gets 403, and with `--llmobs` Langfuse is healthy and has observations. It prints `BOOT_SECONDS` and `SMOKE OK`.
- **The Keycloak smoke:** gets a client_credentials token for client `pap-demo`, checks iss `http://localhost:8080/realms/pap`, aud includes `pap-api`, `tenant_id` is `demo` and scope has `pap:chat`, then checks that no token gets 401 and the token gets 200.
- **Red means:** a service did not boot or a wire between services broke. Read the printed logs first.

### security.yml

- **Triggers:** every pull request, and a weekly cron, `0 6 * * 1` (Monday 06:00 UTC, 11:30 AM in India).
- **`pip-audit`:** `uv export --frozen --no-dev --no-emit-project -o requirements.txt`, then `uvx pip-audit==2.10.1 -r requirements.txt --disable-pip`. It audits runtime dependencies only.
- **`trivy-image`:** builds `pap-api:scan` and runs Trivy `0.69.3` with `image --scanners vuln --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1`. Secret scanning is off for the image on purpose: docstrings inside a third-party SDK matched a secret rule and raised a CRITICAL false positive.
- **`trivy-config`:** `trivy config --severity CRITICAL,HIGH --exit-code 1 .` (Dockerfile, compose, Terraform, Helm), then `trivy fs --scanners secret --skip-dirs .venv --exit-code 1 .` so our own files are still scanned for secrets.
- **Red means:** a new CVE with a fix available, a risky config, or a secret in the tree. The Monday run can go red with no code change, because new CVEs get published.

### infra.yml

- **Triggers:** PRs that touch `deploy/terraform`, `deploy/helm`, `deploy/argocd`, `deploy/chaos`, `deploy/pgbackrest` or `scripts/burst_*.sh`, and by hand.
- **Job `terraform`** (a matrix over the two root modules, `deploy/terraform/eks` and `deploy/terraform/k3s`): `terraform fmt -check -recursive`, `terraform init -backend=false`, `terraform validate`, then `tflint --init && tflint --format compact`. No plan and no apply, so no AWS credentials are needed.
- **Job `manifests`:** Helm `v3.19.0` and kubeconform `v0.7.0`, through `scripts/check_manifests.sh ./kubeconform`. It fills placeholder values (a fake account id, region and bucket), runs `helm lint` and `helm template` with the default and the EKS values, renders the Argo CD Application and the pgBackRest restore cluster, then runs kubeconform in strict mode against Kubernetes 1.34.0 schemas.
- **Also:** `tests/infra/test_burst.py` (12 tests) runs in the normal unit suite on every PR. It checks there is no NAT gateway and no `0.0.0.0/0` ingress, the cost guards and the dead man's switch exist, providers are pinned exactly, there are no secret values in Terraform, destroy removes controller resources before Terraform, `burst_up.sh` needs explicit confirmation and runs preflight first, pods run as a numeric UID, and the chart's env values pass settings validation.

### eval-gate.yml

- **Triggers:** PRs that touch `agent/**`, `evals/**`, `retrieval/**` or the workflow file; push to main (to seed the caches); by hand (`max_usd`, default 0.25).
- **Steps** (60 min timeout): restores `.cache/hotpot` and `.cache/fastembed` (key `hotpot-fastembed-v2`) and `.cache/agent_llm`; runs `evals.agent.run --questions 100 --arms off --no-gate --max-usd ...`; then `evals.gate --judge --max-usd 0.05`, writing `results/gate/report.md` into the step summary; prints `results/gate/baseline_candidate.json`.
- **The rule** (`evals/gate.toml`): per-question scores are compared with `evals/baselines/agent_off.json` by a paired bootstrap. A metric fails when the 95% CI upper bound of (PR minus baseline) is below 0 and the mean drop is at least its `min_effect`. Three things block a PR: F1 (min effect 0.03), judge-correct (0.03, and only while judge kappa is at least 0.6 over at least 100 human labels) and the $0.30 cost cap. Evidence recall, redundant calls and dollars per question are report-only. Signed off 2026-11-27.
- **Why it is cheap:** `.cache/agent_llm` is content-addressed. A rerun with the same prompts replays saved responses and pays nothing.

### eval-agent.yml

- **Triggers:** by hand only (`questions`, default 100; `max_usd`, default 2).
- **Steps** (90 min timeout, pgvector service): `evals.agent.run --dsn postgresql://t:t@localhost:5432/t --questions ... --max-usd ...`. It runs the memory ablation arms (off, on, gated) on HotpotQA and uploads `agent-ablation`. The response cache is saved even when the run fails, so the next try resumes.

### eval-retrieval.yml

- **Triggers:** PRs that touch `retrieval/**` or `evals/retrieval/**`, and by hand (`queries` 200, `corpus_size` 1500).
- **Steps** (80 min timeout, pgvector service, both secrets): `evals.retrieval.run --dsn ... --queries ... --corpus-size ...`, uploading `retrieval-ablation`. Spend is bounded by a time budget for context generation (`--context-budget-min`, default 35) and the content-addressed `.cache/contexts`; variants that run out of budget are reported NOT MEASURED, and a rerun resumes.

### eval-security.yml

- **Triggers:** PRs that touch `guardrails/**`, `evals/security/**` or `sentinel.yaml`; push to main; by hand (`max_usd`, default 1).
- **Steps** (30 min timeout): `evals.security.run --model haiku --max-usd ...` into the step summary, caching `.cache/security_llm`. It measures attack success rate per defense arm.

### eval-tools.yml

- **Triggers:** PRs that touch `agent/tool_retrieval.py` or `evals/tools/**`, and by hand.
- **Steps** (20 min timeout): four runs of `evals.tools.run`, for `--embedder hash` and `fastembed` crossed with `--k 5` and `10`, each writing `results/tools/<embedder>-k<k>.json`. No LLM calls, so it is free.

## The pytest suite

### How it is configured

From `pyproject.toml`:

- `asyncio_mode = "auto"`, so `async def test_...` just works, with a fresh event loop per test.
- `testpaths = ["tests"]`.
- `markers = ["integration: needs the compose core profile running"]` and `addopts = "-m 'not integration'"`. A plain `pytest` skips integration tests, and CI runs them in a second job with `-m integration`.
- The `dev` dependency group holds pytest 9, pytest-asyncio, httpx2, `moto[server]` and `boto3-stubs`, plus ruff, mypy, pre-commit and pip-audit.
- There is no coverage plugin, so line coverage is NOT MEASURED.

Last full local run (this thread, before PR #29): **193 passed, 13 deselected** (the 13 integration tests).

### What each folder proves

Counts are test functions, so parametrized cases count once.

| Folder | Tests | What it proves |
|---|---|---|
| `tests/test_health.py` | 5 | `/healthz` never touches dependencies, `/readyz` returns 503 when one is down, times out a slow one and never leaks a DSN in the error |
| `tests/test_settings.py` | 3 | Env overrides work, PII capture is off by default, an unknown env name is rejected |
| `tests/test_telemetry.py` | 3 | A traced route emits a server span, probes are not traced, metrics use the route template as the label |
| `tests/retrieval` | 22 | Chunking windows and deterministic tenant-scoped ids, RRF rewards agreement, recall and nDCG maths, bootstrap CIs, SciFact mirror fallback; integration: tenant isolation, idempotent upsert, FTS, filtered ANN needing iterative scan |
| `tests/ingest` | 8 | Idempotency key is stable and version-sensitive, poison files, backoff bounds, enqueue dedupe; integration: DLQ and idempotency, retry then success, concurrent migrations are safe |
| `tests/agent` | 35 | Safe calculator, plan-act loop, tenant comes from state and never from model args, budgets stop and degrade, HITL interrupt and resume, compaction never splits a tool group, citation verifier, reflection only on external failure, tool retrieval never widens the role allowlist; integration: SIGKILL mid-run resumes from the checkpoint, HITL survives a process boundary, tools and memory are tenant scoped, tickets are idempotent |
| `tests/mcp` | 15 | SDK client on both protocol eras, tools annotated read-only, tenant only from the token, bad tokens rejected, protected resource metadata, two replicas with no session store; integration: search through the gateway is tenant scoped |
| `tests/a2a` | 7 | Card signed and verified by the SDK client, tampered card rejected, wrong key or untrusted jku rejected, JWKS has only the public key, SendMessage runs as the token's tenant, tasks isolated per tenant |
| `tests/security` | 27 | JWT claims, alg and foreign-key tricks rejected, JWKS kid selection; governance allow, deny, redaction, injection block, operator ticket waits for approval, audit is tenant scoped; PII never reaches the model; spotlighting; taint ledger, plan/data separation, step and trace policy |
| `tests/gateway` | 19 | Rate-limit buckets per tenant and caller, Retry-After, exact and semantic cache hits are tenant and tool scoped, the salient-token guard, an upstream failure becomes an SSE error, a client cancel closes the upstream stream |
| `tests/evals_agent` | 10 | Metric parsing, the cached model charges once and respects the cap, no key means NOT MEASURED instead of a fake number |
| `tests/evals_gate` | 7 | Kappa on known values, judge parsing, label pool hides scores, paired bootstrap, scalar fallback, cost cap |
| `tests/serving` | 8 | The vLLM bench reports every concurrency level, counts upstream errors, TPOT excludes the first token, LiteLLM routes local-vllm with no inline secret, serve flags match the vLLM pin |
| `tests/infra` | 12 | See the infra.yml card |

### The 13 integration tests

They live in six files: `tests/agent/test_agent_integration.py` (5), `tests/retrieval/test_store_integration.py` (3), `tests/retrieval/test_eval_plumbing.py` (1), `tests/ingest/test_ingest_integration.py` (2), `tests/ingest/test_migrate_integration.py` (1) and `tests/mcp/test_mcp_integration.py` (1). Each file starts with the same pattern, from `tests/retrieval/test_store_integration.py:15`:

```python
import os

import pytest

DSN = os.environ.get("PAP_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DSN, reason="PAP_TEST_DATABASE_URL not set"),
]
```

Watch out: if you run `pytest -m integration` without the env var, the tests are skipped, not failed, so a green run proves nothing. Look for "skipped" in the summary line.

### Fakes and test helpers

This is how the suite tests an LLM app without paying for an LLM or a cloud.

| Helper | Where | Stands in for | Used by |
|---|---|---|---|
| `ScriptedModel` | `agent/model.py:61` | The LLM: returns scripted tool calls and answers | Agent unit tests, the crash worker, `bench_agent.py`, `token_chart.py` |
| Scripted policies | `tests/agent/scripted.py` | Ready-made scripts for the model | Unit tests, crash worker, bench |
| `HashEmbedder` | `retrieval/embedding.py:24` | fastembed: a normalised hashing bag-of-words, no model download | Retrieval, memory, cache and tool-retrieval tests (`PAP_EMBEDDER=hash`) |
| `tests/tokens.py` | `token()`, `bearer()`, `auth_settings()` | Keycloak: mints RS256 JWTs with a test key | Every auth-protected API test |
| `tests/mcp/harness.py` | Its own `token()` | The MCP token issuer | MCP tests |
| `ThreadedMotoServer` | `tests/ingest/test_ingest_integration.py:32` | S3, on a free local port | Ingest integration |
| `InMemorySpanExporter` | `tests/conftest.py` | The OTel collector | Telemetry tests assert on real spans |
| `make_client(checks)` | `tests/conftest.py` | Postgres and Redis health checks, swapped for `_ok` or `_down` | Health tests |
| Redis | `tests/gateway/conftest.py` | Uses `PAP_TEST_REDIS_URL`, else starts a throwaway `redis-server` on a free port. In CI a missing Redis fails the run instead of skipping | Gateway tests |
| `tests/agent/crash_worker.py` | Subprocess | A worker that dies mid-run: hangs inside step 3's tool so the test can SIGKILL it | The durability test |
| `gateway/mock_llm.py` | An OpenAI-compatible FastAPI app | The upstream provider: `mock`, `mock-flaky` (always 503), `mock-slow` (0.2 s per chunk) | Compose, smoke, Locust |

A real example of fault injection with no mocks library, from `tests/test_health.py`:

```python
from tests.conftest import _down


def test_readyz_error_never_leaks_dsn(make_client) -> None:
    with make_client({"postgres": _down}) as c:
        text = c.get("/readyz").text
    assert "secret" not in text
    assert "postgresql://" not in text
```

`_down` raises `ConnectionRefusedError("postgresql://user:secret@db/x refused")`, so the test proves the password inside a driver error never reaches the response.

## Run it yourself

```bash
# 0. once
uv sync --frozen
cp .env.example .env              # fill the values; compose reads --env-file .env

# 1. the gate: must be green before any push
uv run ruff check . && uv run ruff format --check . \
  && uv run mypy apps retrieval evals agent mcp_server agent_a2a guardrails gateway serving \
  && uv run pytest -q

# 2. one file, one test, or by keyword
uv run pytest tests/security/test_auth.py -q
uv run pytest -q -k "tenant and not integration"
uv run pytest -q -x --lf          # stop at first failure; rerun last failures only

# 3. integration tests against the compose databases
docker compose -f deploy/compose/docker-compose.yml --env-file .env --profile core up -d postgres rabbitmq
PAP_TEST_DATABASE_URL=postgresql://pap:pap-dev-only@localhost:5432/pap \
PAP_TEST_BROKER_URL=amqp://pap:pap-dev-only@localhost:5672// \
  uv run pytest -q -m integration -s

# 4. the whole stack
docker build -t pap-api:dev .
scripts/compose_smoke.sh            # core + obs
scripts/compose_smoke.sh --llmobs   # + Langfuse (needs about 4 GB free RAM)
scripts/keycloak_smoke.sh           # after the smoke, api already up

# 5. scans, same commands as CI
uv export --frozen --no-dev --no-emit-project -o requirements.txt
uvx pip-audit==2.10.1 -r requirements.txt --disable-pip
docker run --rm -v "$PWD:/repo" -w /repo aquasec/trivy:0.69.3 config --severity CRITICAL,HIGH --exit-code 1 .

# 6. infra
terraform -chdir=deploy/terraform/eks fmt -check -recursive   # and k3s
scripts/check_manifests.sh ./kubeconform

# 7. pre-commit hooks (ruff, ruff-format, mypy on apps retrieval evals)
uv run pre-commit install && uv run pre-commit run --all-files
```

In compose, Postgres and RabbitMQ both use the user `pap`, with the password from `POSTGRES_PASSWORD` and `RABBITMQ_PASSWORD` in `.env`, defaulting to `pap-dev-only`. Swap in your values if you set them. The Trivy line in step 5 is the same `docker run` form the workflow uses.

## Evals as tests

Evals answer "is it good?", where tests answer "is it correct?". Each one is a module you can run, with a dollar cap where it calls a paid model.

| Eval | Question | Data | Headline result | Where |
|---|---|---|---|---|
| `evals.retrieval.run` | Which retrieval setup finds the evidence? | SciFact (BEIR) | Hybrid + rerank Recall@20 0.947 [0.917, 0.974]; dense alone 0.925 at 54 ms p50 | RESULTS, Phase 1A |
| `evals.agent.run` | Does experience memory help the agent? | HotpotQA | First PR #8 run: off 0.487, on 0.432, gated 0.403 F1, so the gate correctly failed | RESULTS, Phase 3C |
| `evals.gate` | Did this PR make answers worse? | 100 HotpotQA questions + human labels | Haiku judge kappa 0.827 [0.657, 0.960] vs F1-rule 0.241, so the judge drives the gate | RESULTS, Phase 6A |
| `evals.security.run` | Can injected documents make the agent misbehave? | Injected-doc suite | Scripted worst case (the model obeys every injection): attack success none 100%, step + trace policy 88% (exfil 0%), CaMeL-lite 0%. Haiku in CI: none 30%, CaMeL-lite 0%, at the cost of benign accuracy 100% to 85% | RESULTS, Phase 5B |
| `evals.tools.run` | Does tool retrieval pick the right tools as the catalog grows? | Generated catalogs of n tools, gold tool per query | Recall@k and spec tokens saved, hash vs fastembed | RESULTS, Phase 3C |

The method behind each one (bootstrap CIs, kappa, MAST tags) is in the Research lab tab.

## Benchmarks and drills

| Script | Measures | Headline | Run |
|---|---|---|---|
| `scripts/bench_probes.py` | Probe latency, sequential, 20 warm-up calls | `/healthz` p50 1.41 ms, p99 2.22 ms; `/readyz` p50 10.67 ms; `/v1/ping` p50 1.68 ms (n=1000) | `uv run python scripts/bench_probes.py -n 1000` |
| `scripts/bench_agent.py` | Graph and checkpointer cost with the scripted model; SIGKILL resume | AsyncPostgresSaver run p50 67.8 ms, about 2.2 ms per super-step; resume p50 23 ms | `PAP_TEST_DATABASE_URL=... uv run python scripts/bench_agent.py -n 50 --kills 10` |
| `scripts/bench_governance.py` | mcp-rbac-gateway overhead per tool call | Raw tool 3.9 µs; governed and allowed p50 2.08 ms, p95 2.63 ms | `uv run python scripts/bench_governance.py -n 2000` |
| `scripts/bench_mcp.py` | MCP `tools/call` direct vs through the gateway | 2.63 ms vs 6.07 ms p50 | `uv run python scripts/bench_mcp.py -n 1000` |
| `scripts/bench_gateway.py` | Cache lookup cost on real Redis | Exact hit p50 0.11 ms | `uv run python scripts/bench_gateway.py --redis redis://127.0.0.1:6379/15 -n 1000` |
| `loadtest/locustfile.py` (local) | SSE through api, LiteLLM, mock | First token p50 87 ms on a miss, 5 ms on an exact hit; 0 failures | See `loadtest/README.md` |
| `serving/bench.py` | vLLM TTFT, TPOT, tokens/s per arm on an L40S | prefix + EAGLE-3 gave 11.4x baseline tokens/s at concurrency 32, TTFT p95 314 ms | `serving/run_all.sh` on the GPU box |
| `scripts/token_chart.py` | Estimated context size per model call, compaction off vs on, 12 scripted search steps | Prints a Mermaid xychart and the raw series | `uv run python scripts/token_chart.py` |
| Locust on EKS | 100 users, 600 s, 6 replicas | 230 req/s, p95 390 ms, 0 failures | `deploy/results/p8.3/` |
| Chaos Mesh pod-kill | Failures under the same load | 0.24% failed (ALB 502 and 504), p95 430 ms: PASS | `deploy/chaos/pod-kill.yaml` |
| KEDA scale-out | Replicas under load | 2 to 6 in 1.5 to 2 min, back to 2: PASS | Phase 8 |
| pgBackRest restore drill | Backup really restores | Marker found, RTO 429 s: PASS with a caveat | `deploy/pgbackrest/restore_drill.sh` |

All numbers come from `docs/RESULTS.md`, with the commit and machine recorded next to each.

## What is not tested

Say these plainly if asked. Each one is a choice made for cost or scope, not something forgotten.

- **Line coverage.** No coverage plugin is installed, so there is no percentage. NOT MEASURED.
- **A real GPU in CI.** Compose routes `local-vllm` to the mock. Real vLLM ran once, by hand, on a rented L40S in Phase 7. The serving tests check the config and flags only.
- **A real cloud apply in CI.** `infra.yml` validates and lints; it never plans or applies. The only real EKS run was the one-day burst on 2026-11-28, started by hand.
- **Load, chaos, autoscaling and restore.** Each ran once, during the burst. They do not run on PRs.
- **Paid evals on every PR.** They run only when their paths change, or by hand, with dollar caps. `eval-agent` is by hand only.
- **Interactive login.** The Keycloak smoke covers only the client_credentials flow. No browser authorization-code login is tested.
- **Type checking of tests and scripts.** mypy checks the nine application packages, not `tests/`, `scripts/` or `loadtest/`. The pre-commit mypy hook is narrower again (`apps retrieval evals`), so CI can catch type errors that pre-commit let through.
- **Other platforms.** CI runs Linux and Python 3.12 only.
- **Automatic dependency updates.** There is no Dependabot or Renovate config; `.github/` holds only workflows. The weekly pip-audit and Trivy runs catch known CVEs, and upgrades are done by hand with an ADR when they touch a SPEC pin.
- **The MCP server in compose.** It is tested in-process (ASGI transports) and benchmarked, but compose does not boot it, so the smoke does not cover it. (The A2A agent service is in compose since Phase 9.5, ADR 016.)

## Testing gotchas we hit

- **Integration tests skip silently** when `PAP_TEST_DATABASE_URL` is missing. CI sets it; locally, check the summary line.
- **Gateway tests fail instead of skipping in CI** when Redis is missing, on purpose, so a broken service definition cannot pass quietly.
- **Trivy's secret scanner** flagged docstrings inside a third-party SDK as CRITICAL. The fix was vuln-only scanning for the image plus a separate secret scan of our own tree, not an ignore file.
- **eval-gate also runs on push to main**, only to seed the caches, so the first PR run after a merge replays responses instead of paying for them.
- **ruff formats Python code blocks inside Markdown files**, including these docs. Every Python fence has to be valid, complete code, or `ruff format --check` fails the gate.
- **Shell scripts must keep LF line endings.** `.gitattributes` forces `*.sh eol=lf`, because a CRLF checkout breaks the shebang line.
